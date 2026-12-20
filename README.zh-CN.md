# MC 整合包自动安装脚本

一个无第三方依赖的 Python 小脚本，用来给**自己搭的一台 Minecraft 服务器**装或更新 CurseForge 整合包。

写它的原因很实际：手动同步整合包很容易出错，加载器或某个模组版本差一点，服务器就起不来，回滚更麻烦。

## 它做什么

1. 用整合包 slug 查 CurseForge 公开 API（`/v1/mods/search`，game id 432，class id 4471）。
2. 列出该整合包的文件，取最新一版（可按 Minecraft 版本、加载器过滤），若作者提供了服务器包则优先用服务器包。
3. 从 **CurseForge 官方 CDN** 直接下载这个压缩包。
4. 读包内 `manifest.json`，把 `overrides/` 里的配置写进服务器目录，再按清单里的 `projectID` / `fileID` 逐个从官方 CDN 拉取模组。
5. 把已安装的整合包文件 id 记在 `.cf-install.json`，下次运行时直接提示“已是最新”并跳过。

## 它不做的事

- 不镜像、不转存、不二次打包、不代理任何模组文件。
- 不开公网服务、不多用户共享 Key。
- 作者关闭了第三方下载的文件，只报告并跳过，不绕开。
- 不抓网页，只走文档里的 REST 接口。

接口响应会在本地缓存 24 小时，所以一次普通更新只消耗少量请求：一次搜索、一次文件列表，再加上有变化的模组的下载。

## 使用前的准备

- Python 3.9 及以上（只用标准库）
- 对应加载器的服务端 jar（Forge / NeoForge / Fabric / Quilt）和 Java
- 环境变量里的 `CF_API_KEY`——**只有 API 模式需要，离线模式完全不用**

## 没有 Key 也能用：离线模式

API Key 是按开发者逐个审核发放的，可能等很久。不用等：在浏览器里到整合包页面点 **Server Pack** 下载压缩包（这一步不需要任何 key），然后本地安装。

```bash
python install_modpack.py --from-archive D:/Downloads/pack-server.zip ^
    --copy-mods-from D:/Prism/instances/pack/mods ^
    --server-dir D:/mc/server
```

离线模式**不发任何网络请求**，也不碰 API。它读取 zip 里的 `manifest.json`，打印 MC 版本与加载器，把 `overrides/` 写进服务器目录，再把 `--copy-mods-from` 下找到的所有 `.jar`（可以是你启动器实例的 `mods/` 目录）拷进 `mods/`。已存在且内容完全一致的文件会跳过，重复运行是安全的。

同时会生成 `mods-checklist.csv`，列出清单里要求的每个模组及其项目页、文件页，方便你对照看还差哪些需要手动下载。这个文件完全来自你手上的整合包，不含任何 API 数据。

## 快速开始

```bash
cp .env.example .env          # 填上 CF_API_KEY
python install_modpack.py --slug all-the-mods-9 --server-dir D:/mc/server --dry-run
python install_modpack.py --slug all-the-mods-9 --server-dir D:/mc/server
```

正式安装前先停服务器，装完再启动，首次启动记得同意 `eula.txt`。

## 常用参数

`--slug` 整合包 slug（也可用 `MODPACK_SLUG`），`--from-archive` 离线模式，指向本地整合包 zip，`--copy-mods-from` 从这个目录拷 `.jar` 进 `mods/`，`--checklist` 清单文件位置，`--no-checklist` 不生成清单，`--server-dir` 目标目录，`--game-version` 按 MC 版本过滤，`--loader` 指定加载器，`--file-id` 锁定某个具体版本，`--skip-mods` 只更新配置不下载模组，`--include-optional` 连可选模组一起装，`--force` 强制重装，`--dry-run` 只解析不写入。

## 注意

`.env` 已在 `.gitignore` 里，Key 不要提交进仓库。脚本会停止在“作者不允许第三方下载”的文件上并给出提示，遇到这种情况请去整合包页面手动下载对应版本，再用 `--file-id` 指过去。整合包页面建议在你自己的服务器说明里留个链接，让作者拿到应有的下载量。