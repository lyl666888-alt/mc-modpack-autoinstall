# MC Modpack Auto-Installer

A small, dependency-free Python script that installs or updates a CurseForge
modpack on **one self-hosted Minecraft server** — the kind of box a few friends
play on.

It exists because keeping a modpack in sync by hand is fragile: one mismatched
loader or mod version and the server refuses to start, and rolling back is
painful.

## What it does

1. Looks up the modpack by slug through the public CurseForge API
   (`/v1/mods/search`, game id 432, class id 4471).
2. Lists the pack's files and picks the newest one (optionally filtered by
   Minecraft version and mod loader), preferring the author's dedicated server
   pack when one exists.
3. Downloads that archive **directly from the official CurseForge CDN**.
4. Reads `manifest.json` from the archive, applies `overrides/` into the server
   directory, and fetches each mod the manifest lists — again straight from the
   official CDN, addressed by `projectID` / `fileID`.
5. Records the installed pack file id in `.cf-install.json` so the next run can
   tell you "already up to date" and skip everything.

## What it deliberately does **not** do

- No mirroring, re-hosting, re-packing or proxying of mod files.
- No public HTTP service, no multi-user access, no key sharing.
- No downloading of files where the author disabled third-party distribution —
  those are reported and skipped.
- No scraping of the website: everything goes through the documented REST API.

Metadata responses are cached on disk for 24 hours, so a normal update costs a
handful of API calls: one search, one file list, then one download per changed
mod.

## Requirements

- Python 3.9+ (standard library only)
- Java + a Minecraft server jar for the pack's loader (Forge / NeoForge / Fabric / Quilt)
- A CurseForge API key in `CF_API_KEY` — **only for API mode**; offline mode needs none

## No API key yet? Use offline mode

API access is granted per developer, by application and manual review, so the key
can take a while to arrive. You do not have to wait: download the pack's **Server
Pack** zip from its CurseForge page in a browser (no key involved), then install it
locally.

```bash
python install_modpack.py --from-archive D:/Downloads/pack-server.zip \
    --copy-mods-from D:/Prism/instances/pack/mods \
    --server-dir D:/mc/server
```

Offline mode makes **no network calls** and never touches the API. It reads
`manifest.json` from the zip, prints the Minecraft version and loader, writes
`overrides/` into the server directory, and copies every `.jar` it finds under
`--copy-mods-from` (a launcher instance's `mods/` folder, or a folder you filled
by hand) into `mods/`. Files already present and byte-identical are skipped, so the
command is safe to re-run.

It also writes `mods-checklist.csv`: every entry the manifest asks for, with its
project and file page, so you can see at a glance which mods you still have to
fetch by hand. Nothing in that file comes from the API — it is derived from the
pack archive you already have.

## Quick start

```bash
cp .env.example .env          # then fill in CF_API_KEY
python install_modpack.py --slug all-the-mods-9 --server-dir D:/mc/server --dry-run
python install_modpack.py --slug all-the-mods-9 --server-dir D:/mc/server
```

Stop the Minecraft server before running the real install, start it afterwards,
and accept `eula.txt` on first launch.

## Options

| Flag | Meaning |
| --- | --- |
| `--slug` | modpack slug from its CurseForge URL (or `MODPACK_SLUG`) |
| `--from-archive` | offline mode: install a local pack / server-pack zip, no key |
| `--copy-mods-from` | offline mode: copy every `.jar` under this folder into `mods/` |
| `--checklist` | offline mode: where to write `mods-checklist.csv` |
| `--no-checklist` | offline mode: skip the checklist file |
| `--server-dir` | target server directory (`SERVER_DIR`, default `./server`) |
| `--game-version` | filter pack files by Minecraft version, e.g. `1.20.1` |
| `--loader` | filter by `forge`, `neoforge`, `fabric`, `quilt`, `liteloader` |
| `--file-id` | pin one specific pack file instead of "newest" |
| `--skip-mods` | only apply overrides/configs, download no mods |
| `--include-optional` | also install manifest entries marked optional |
| `--force` | reinstall even when the state file says up to date |
| `--dry-run` | resolve everything, download nothing |
| `--cache-dir`, `--download-dir`, `--no-cache` | storage and caching knobs |

## Configuration

| Variable | Purpose |
| --- | --- |
| `CF_API_KEY` | CurseForge API key (`x-api-key` header) |
| `MODPACK_SLUG` | default modpack slug |
| `SERVER_DIR` | default server directory |

`.env` is read automatically and is git-ignored; keep the key out of the repo
and out of shell history.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | success, or already up to date |
| 2 | configuration problem (missing key, slug, or archive) |
| 3 | API or network error |
| 4 | the file has no third-party download URL (author opt-out) |

Offline mode only returns 0 or 2: it has no network path that could fail with 3 or
be blocked with 4.

## Contributing to mod authors

The pack and every mod are fetched from CurseForge, so downloads and ad
impressions stay with the platform and the authors. The script stores no copy of
the mod list beyond the server it installs into.

## License

MIT — see [LICENSE](LICENSE).

---

中文快速说明见 [README.zh-CN.md](README.zh-CN.md)。