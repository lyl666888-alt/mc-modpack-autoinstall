#!/usr/bin/env python3
"""CurseForge modpack auto-installer for a small self-hosted Minecraft server.

The script only *reads* the public CurseForge REST API (modpack metadata, file
metadata, official download URLs) and then downloads archives straight from the
official CurseForge CDN. Nothing is mirrored, re-packed or re-hosted, and all
requests are cached locally for 24 hours to keep API traffic low.

Typical use:

    cp .env.example .env        # then fill in CF_API_KEY
    python install_modpack.py --slug all-the-mods-9 --server-dir D:/mc/server

No API key? Download the pack's server pack zip yourself and install it offline:

    python install_modpack.py --from-archive D:/Downloads/pack-server.zip \
        --copy-mods-from D:/Prism/instances/pack/mods --server-dir D:/mc/server

Run with --dry-run first to see which pack version would be installed.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

API_BASE = "https://api.curseforge.com"
MINECRAFT_GAME_ID = 432
MODPACK_CLASS_ID = 4471
USER_AGENT = "cf-modpack-autoinstall/1.0"
STATE_FILE = ".cf-install.json"
CACHE_TTL = 24 * 60 * 60

# modLoaderType values used by the CurseForge API
LOADERS = {
    "forge": 1,
    "cauldron": 2,
    "liteloader": 3,
    "fabric": 4,
    "quilt": 5,
    "neoforge": 6,
}

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_API = 3
EXIT_BLOCKED = 4


# --------------------------------------------------------------------------- #
# configuration helpers
# --------------------------------------------------------------------------- #
def load_dotenv(path: Path) -> None:
    """Minimal .env reader: KEY=value lines, '#' comments, no interpolation."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def cache_path(cache_dir: Path, url: str) -> Path:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    return cache_dir / f"{digest}.json"


def human_bytes(num: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} GB"


# --------------------------------------------------------------------------- #
# API access
# --------------------------------------------------------------------------- #
class ApiError(RuntimeError):
    pass


def api_get(path: str, params: dict | None, api_key: str, cache_dir: Path,
            use_cache: bool = True) -> dict:
    query = f"?{urllib.parse.urlencode(params)}" if params else ""
    url = f"{API_BASE}{path}{query}"

    cached = cache_path(cache_dir, url)
    if use_cache and cached.is_file() and time.time() - cached.stat().st_mtime < CACHE_TTL:
        return json.loads(cached.read_text(encoding="utf-8"))

    req = urllib.request.Request(url, headers={
        "Accept": "application/json",
        "x-api-key": api_key,
        "User-Agent": USER_AGENT,
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise ApiError(f"HTTP {exc.code} for {path}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ApiError(f"network error for {path}: {exc.reason}") from exc

    cache_dir.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def resolve_modpack(slug: str, api_key: str, cache_dir: Path) -> tuple[int, str]:
    data = api_get("/v1/mods/search", {
        "gameId": MINECRAFT_GAME_ID,
        "classId": MODPACK_CLASS_ID,
        "slug": slug,
        "pageSize": 10,
    }, api_key, cache_dir)

    matches = data.get("data") or []
    exact = [m for m in matches if str(m.get("slug", "")).lower() == slug.lower()]
    if not exact and matches:
        exact = matches[:1]
    if not exact:
        raise ApiError(f"no modpack found for slug '{slug}'")
    return int(exact[0]["id"]), exact[0].get("name", slug)


def list_pack_files(mod_id: int, game_version: str | None, loader: str | None,
                    api_key: str, cache_dir: Path) -> list[dict]:
    params: dict = {"pageSize": 50}
    if game_version:
        params["gameVersion"] = game_version
    if loader:
        params["modLoaderType"] = LOADERS[loader]

    files = api_get(f"/v1/mods/{mod_id}/files", params, api_key, cache_dir).get("data") or []
    if not files and len(params) > 1:
        # too narrow a filter, fall back to the unfiltered list
        files = api_get(f"/v1/mods/{mod_id}/files", {"pageSize": 50},
                        api_key, cache_dir).get("data") or []
    files.sort(key=lambda item: item.get("fileDate", ""), reverse=True)
    return files


def get_file(mod_id: int, file_id: int, api_key: str, cache_dir: Path) -> dict:
    return api_get(f"/v1/mods/{mod_id}/files/{file_id}", None, api_key, cache_dir)["data"]


# --------------------------------------------------------------------------- #
# download helpers
# --------------------------------------------------------------------------- #
def sha1_of(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path, label: str = "") -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total and sys.stderr.isatty():
                pct = done * 100 / total
                sys.stderr.write(f"\r  {label or dest.name}: {pct:5.1f}% "
                                 f"({human_bytes(done)} / {human_bytes(total)})")
    if total and sys.stderr.isatty():
        sys.stderr.write("\n")
    tmp.replace(dest)
    return dest


def verify_hash(file_path: Path, file_record: dict) -> None:
    """Complain (but do not fail) if the published SHA-1 does not match."""
    for entry in file_record.get("hashes") or []:
        if entry.get("algo") == 1:  # 1 == SHA-1 in the CurseForge API
            expected = str(entry.get("value", "")).lower()
            actual = sha1_of(file_path)
            if expected and expected != actual:
                raise ApiError(f"hash mismatch for {file_path.name}")
            return


# --------------------------------------------------------------------------- #
# archive handling
# --------------------------------------------------------------------------- #
def extract_overrides(archive: Path, target: Path, prefix: str = "overrides/") -> int:
    count = 0
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            if info.is_dir() or not info.filename.startswith(prefix):
                continue
            relative = info.filename[len(prefix):]
            out_path = (target / relative).resolve()
            if not str(out_path).startswith(str(target.resolve())):
                print(f"  ! skipped unsafe path: {info.filename}", file=sys.stderr)
                continue
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, out_path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            count += 1
    return count


def extract_flat(archive: Path, target: Path) -> int:
    count = 0
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            out_path = (target / info.filename).resolve()
            if not str(out_path).startswith(str(target.resolve())):
                print(f"  ! skipped unsafe path: {info.filename}", file=sys.stderr)
                continue
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, out_path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            count += 1
    return count


def read_manifest(archive: Path) -> dict | None:
    with zipfile.ZipFile(archive) as zf:
        if "manifest.json" not in zf.namelist():
            return None
        return json.loads(zf.read("manifest.json").decode("utf-8"))


# --------------------------------------------------------------------------- #
# offline mode: install a pack archive you downloaded by hand (no API key)
# --------------------------------------------------------------------------- #
def count_overrides(archive: Path, prefix: str = "overrides/") -> int:
    with zipfile.ZipFile(archive) as zf:
        return sum(1 for info in zf.infolist()
                   if not info.is_dir() and info.filename.startswith(prefix))


def mod_jars(source: Path) -> list[Path]:
    """Every .jar under a folder (recursive) or the single jar that was passed."""
    if source.is_file():
        return [source] if source.suffix.lower() == ".jar" else []
    return sorted(p for p in source.rglob("*.jar") if p.is_file())


def copy_mod_jars(source: Path, mods_dir: Path, force: bool) -> tuple[int, int]:
    copied = skipped = 0
    mods_dir.mkdir(parents=True, exist_ok=True)
    for jar in mod_jars(source):
        dest = mods_dir / jar.name
        if dest.is_file() and not force and dest.stat().st_size == jar.stat().st_size \
                and sha1_of(dest) == sha1_of(jar):
            skipped += 1
            continue
        shutil.copy2(jar, dest)
        copied += 1
    return copied, skipped


def write_checklist(path: Path, entries: list[dict], include_optional: bool) -> int:
    """A reference list of every mod the manifest asks for, with its web pages."""
    rows = []
    for entry in entries:
        if not entry.get("required") and not include_optional:
            continue
        project_id, file_id = entry.get("projectID"), entry.get("fileID")
        rows.append({
            "projectID": project_id,
            "fileID": file_id,
            "required": "yes" if entry.get("required") else "optional",
            "project_page": f"https://www.curseforge.com/projects/{project_id}",
            "file_page": f"https://www.curseforge.com/projects/{project_id}/files/{file_id}",
        })
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["projectID", "fileID", "required",
                                                    "project_page", "file_page"])
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def run_from_archive(args, server_dir: Path) -> int:
    """Offline install: no API call, no key, everything from a local archive."""
    archive = Path(args.from_archive).expanduser()
    if not archive.is_file():
        print(f"error: archive not found: {archive}", file=sys.stderr)
        return EXIT_CONFIG

    print(f"archive : {archive.resolve()} ({human_bytes(archive.stat().st_size)})")
    print(f"target  : {server_dir.resolve()}")

    manifest = read_manifest(archive)
    if manifest is None:
        print("manifest: none — treating it as a plain server pack")
        pending = count_overrides(archive, "") if args.dry_run else None
        if args.dry_run:
            print(f"dry run : would extract {pending} files")
            return EXIT_OK
        count = extract_flat(archive, server_dir)
        print(f"extracted {count} files into the server directory")
        return EXIT_OK

    mc = manifest.get("minecraft", {})
    loader_id = ", ".join(item.get("id", "?") for item in mc.get("modLoaders", []))
    print(f"manifest: Minecraft {mc.get('version', '?')} / {loader_id or 'unknown loader'}")

    entries = manifest.get("files", [])
    required = sum(1 for e in entries if e.get("required"))
    print(f"mods    : {required} required, {len(entries) - required} optional in the manifest")

    if args.dry_run:
        print(f"dry run : would write {count_overrides(archive)} override files, "
              f"copy nothing")
        return EXIT_OK

    count = extract_overrides(archive, server_dir)
    print(f"overrides: {count} files written")

    mods_dir = server_dir / "mods"
    if args.copy_mods_from:
        source = Path(args.copy_mods_from).expanduser()
        if not source.exists():
            print(f"error: --copy-mods-from path not found: {source}", file=sys.stderr)
            return EXIT_CONFIG
        copied, skipped = copy_mod_jars(source, mods_dir, force=args.force)
        print(f"mods    : {copied} copied, {skipped} already identical in {mods_dir.name}/")
    elif args.skip_mods:
        print("mods    : skipped on request")
    else:
        existing = len(list(mods_dir.glob("*.jar"))) if mods_dir.is_dir() else 0
        print(f"mods    : {existing} jars already in {mods_dir.name}/ — "
              f"pass --copy-mods-from <folder> to fill them from a client instance")

    checklist = Path(args.checklist) if args.checklist else None
    if checklist and not args.no_checklist:
        written = write_checklist(checklist, entries, args.include_optional)
        print(f"checklist: {written} entries -> {checklist}")

    server_dir.mkdir(parents=True, exist_ok=True)
    (server_dir / STATE_FILE).write_text(json.dumps({
        "source": "from-archive",
        "packFile": archive.name,
        "archiveSha1": sha1_of(archive),
        "installedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\ndone. Stop the server before this step next time, then start it again.")
    print("Reminder: accept eula.txt and keep the modpack page linked in your notes.")
    return EXIT_OK


# --------------------------------------------------------------------------- #
# main flow
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install or update a CurseForge modpack on a self-hosted "
                    "Minecraft server. Two modes: API mode (metadata via the "
                    "CurseForge REST API, archives from the official CDN) or "
                    "--from-archive mode (a pack zip you downloaded by hand, no "
                    "API key needed).")
    parser.add_argument("--slug", help="modpack slug, e.g. all-the-mods-9 "
                                       "(default: $MODPACK_SLUG)")
    parser.add_argument("--from-archive", metavar="ZIP",
                        help="offline mode: install a local pack/server-pack zip; "
                             "no API key and no network access are used")
    parser.add_argument("--copy-mods-from", metavar="DIR",
                        help="offline mode: copy every .jar found under DIR into "
                             "mods/ (e.g. the mods/ folder of your launcher instance)")
    parser.add_argument("--checklist", metavar="CSV", default="mods-checklist.csv",
                        help="offline mode: where to write the mod reference list "
                             "(default: mods-checklist.csv next to the script)")
    parser.add_argument("--no-checklist", action="store_true",
                        help="offline mode: do not write the checklist file")
    parser.add_argument("--server-dir", help="Minecraft server directory "
                                             "(default: $SERVER_DIR or ./server)")
    parser.add_argument("--game-version", help="filter files by MC version, e.g. 1.20.1")
    parser.add_argument("--loader", choices=sorted(LOADERS), help="filter files by mod loader")
    parser.add_argument("--file-id", type=int, help="pin an explicit modpack file id")
    parser.add_argument("--skip-mods", action="store_true",
                        help="only apply overrides/configs, do not download mods")
    parser.add_argument("--include-optional", action="store_true",
                        help="also install files marked optional in the manifest")
    parser.add_argument("--force", action="store_true", help="reinstall even if up to date")
    parser.add_argument("--dry-run", action="store_true", help="resolve and report, download nothing")
    parser.add_argument("--cache-dir", default=".cache", help="metadata cache directory")
    parser.add_argument("--download-dir", default="downloads", help="where archives are kept")
    parser.add_argument("--no-cache", action="store_true", help="ignore the metadata cache")
    args = parser.parse_args(argv)

    load_dotenv(Path(".env"))
    server_dir = Path(args.server_dir or os.environ.get("SERVER_DIR", "./server")).expanduser()

    if args.from_archive:
        return run_from_archive(args, server_dir)

    api_key = os.environ.get("CF_API_KEY", "").strip()
    if not api_key:
        print("error: CF_API_KEY is not set (put it in .env or export it). "
              "If you downloaded the pack zip yourself, use --from-archive instead.",
              file=sys.stderr)
        return EXIT_CONFIG

    slug = args.slug or os.environ.get("MODPACK_SLUG", "").strip()
    if not slug:
        print("error: --slug is required (or set MODPACK_SLUG).", file=sys.stderr)
        return EXIT_CONFIG

    cache_dir = Path(args.cache_dir)
    download_dir = Path(args.download_dir)
    use_cache = not args.no_cache

    try:
        mod_id, pack_name = resolve_modpack(slug, api_key, cache_dir)
        print(f"modpack : {pack_name} (id {mod_id})")

        if args.file_id:
            pack_file = get_file(mod_id, args.file_id, api_key, cache_dir)
        else:
            files = list_pack_files(mod_id, args.game_version, args.loader, api_key, cache_dir)
            if not files:
                print("error: the modpack has no files matching the filter.", file=sys.stderr)
                return EXIT_API
            pack_file = files[0]

        print(f"version : {pack_file.get('displayName')} "
              f"(file id {pack_file['id']}, {pack_file.get('fileDate', '')[:10]})")

        state_file = server_dir / STATE_FILE
        previous = {}
        if state_file.is_file():
            previous = json.loads(state_file.read_text(encoding="utf-8"))
        if previous.get("packFileId") == pack_file["id"] and not args.force:
            print("server  : already up to date, nothing to do (use --force to reinstall)")
            return EXIT_OK

        target_file = pack_file
        server_pack_id = pack_file.get("serverPackFileId")
        if server_pack_id:
            target_file = get_file(mod_id, server_pack_id, api_key, cache_dir)
            print(f"archive : server pack {target_file['id']} "
                  f"({target_file.get('fileName')})")
        else:
            print(f"archive : {target_file.get('fileName')} (no dedicated server pack)")

        url = target_file.get("downloadUrl")
        if not url:
            print("error: this file has no download URL. The author did not allow "
                  "third-party downloads; download the pack manually from "
                  "curseforge.com and point --file-id at a file that allows it.",
                  file=sys.stderr)
            return EXIT_BLOCKED

        print(f"target  : {server_dir.resolve()}")
        if args.dry_run:
            print("dry run : stopping before download.")
            return EXIT_OK

        archive = download_dir / str(target_file.get("fileName") or f"{target_file['id']}.zip")
        if not archive.is_file():
            download(url, archive, label=archive.name)
        verify_hash(archive, target_file)

        server_dir.mkdir(parents=True, exist_ok=True)
        manifest = read_manifest(archive)

        if manifest is None:
            count = extract_flat(archive, server_dir)
            print(f"extracted {count} files into the server directory")
        else:
            mc = manifest.get("minecraft", {})
            loader_id = ", ".join(item.get("id", "?") for item in mc.get("modLoaders", []))
            print(f"manifest: Minecraft {mc.get('version', '?')} / {loader_id or 'unknown loader'}")

            count = extract_overrides(archive, server_dir)
            print(f"overrides: {count} files written")

            entries = manifest.get("files", [])
            if args.skip_mods:
                print(f"mods    : skipped on request ({len(entries)} entries in manifest)")
            else:
                installed, skipped = 0, 0
                for entry in entries:
                    if not entry.get("required") and not args.include_optional:
                        skipped += 1
                        continue
                    project_id, file_id = entry.get("projectID"), entry.get("fileID")
                    try:
                        record = get_file(int(project_id), int(file_id), api_key, cache_dir)
                    except ApiError as exc:
                        print(f"  ! {project_id}/{file_id}: {exc}", file=sys.stderr)
                        skipped += 1
                        continue
                    file_url = record.get("downloadUrl")
                    if not file_url:
                        print(f"  ! {record.get('fileName')}: no third-party download "
                              f"allowed, skipped", file=sys.stderr)
                        skipped += 1
                        continue
                    name = record.get("fileName") or f"{file_id}.jar"
                    mod_path = server_dir / "mods" / name
                    if mod_path.is_file() and not args.force:
                        installed += 1
                        continue
                    download(file_url, mod_path, label=name)
                    installed += 1
                print(f"mods    : {installed} installed, {skipped} skipped")

        state_file.write_text(json.dumps({
            "packId": mod_id,
            "packName": pack_name,
            "packFileId": pack_file["id"],
            "packFile": pack_file.get("fileName"),
            "installedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }, indent=2, ensure_ascii=False), encoding="utf-8")

        print("\ndone. Stop the server before this step next time, then start it again.")
        print("Reminder: accept eula.txt and keep the modpack page linked in your notes.")
        return EXIT_OK

    except ApiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_API
    except KeyboardInterrupt:
        print("\ninterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())