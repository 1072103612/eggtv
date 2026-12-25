# 蛋壳影院

门店订阅地址固定为 **https://1072103612.github.io/eggtv/tvbox_config.json**。启用 COS 后无需改地址，电视重新加载订阅即可使用新资产。

## 目录

| 路径 | 用途 |
| --- | --- |
| `tvbox_config.json` | 主订阅。`_proxy`、`_cdn`、`_accelerated`、`_accelerated_alt` 四个同名前缀入口与它逐字节一致 |
| `eggtv_sync.json` | 唯一的 tvbox 配置，使用 qist 的 raw 上游及 jsDelivr 候补 |
| `jar/mirror-*.jar`、`deps/<sha256>/` | 按内容寻址的爬虫和递归依赖。`jar/tvbox_spider.jar` 与正式爬虫一致 |
| `search_state.json`、`retention_manifest.json` | 暂停搜索的站点、当前及历史资产清单 |
| `tvbox_config_local.json`、`jar/spider.jar` | 局域网兜底，自动同步不改动 |
| `connection_test.json`、`_config.yml` | 连接测试、Pages 构建设置 |
| `tools/`、`tests/` | Python 3.12 标准库脚本及测试 |

## 自动同步

Actions → **Sync Sources** 每 6 小时运行一次，也可在 `main` 上手动运行。填写 `upstream_url` 只产生隔离预览，不使用 COS 凭据，也不会提交。摘要见运行页面，详细 JSON 在 Artifacts 中。

首页入口固定为 `drpy_js_豆瓣`。在 `eggtv_sync.json` 中用 `rename_first` 设置显示名，用 `homepage_fallback.source_key` 选择来源，可选的 `source_api` 用于校验接口。当前显示「🎬 欢迎来到蛋壳影院」，使用「天堂」的 `csp_AppDrama`。回滚时仍兼容独播影视等旧版首页。主源整套校验失败后重试候补，两个来源都失败则保留上一版。资产变化时更新留存清单，保留当前版本和近 30 天最多 5 个历史版本，最近 2 个回滚版本不受天数限制。清理仅涉及 Git 中的托管资产。

Pages 使用 `main` 根目录发布。工作流需要写入仓库与请求 Pages 构建的权限，仅在内容变化时提交一次。可用以下命令在本地验证。

```sh
python -m unittest discover -s tests -v
python tools/eggtv_sync.py --dry-run
python tools/verify_published.py --local-only --repo-root .artifacts/preview
```

## 腾讯云 COS · 广州

在 GitHub 的 Settings → Secrets and variables → Actions 中设置仓库 Secrets。前三项未配齐时继续使用 GitHub Pages。

| Secret | 内容 |
| --- | --- |
| `TENCENT_COS_SECRET_ID` | 有权读取、写入目标对象的账号 ID |
| `TENCENT_COS_SECRET_KEY` | 对应密钥 |
| `TENCENT_COS_BUCKET` | 包含 APPID 后缀的桶名 |
| `TENCENT_COS_REGION` | 可选，默认 `ap-guangzhou` |
| `TENCENT_COS_BASE_URL` | 可选，默认 `https://<BUCKET>.cos.<REGION>.myqcloud.com`，可换成指向同一桶的 HTTPS 域名 |

允许匿名读取发布对象，写入须鉴权。工作流先对哈希资产执行 HEAD，大小一致则跳过上传，再从公网逐个匿名 GET 比对完整内容。全部通过后才上传连接测试和五份订阅，主订阅最后切换。资产缓存一年，订阅缓存 5 分钟。COS 失败会阻止本轮 Git 提交。

## 一键回滚

进入 **Actions → Sync Sources → Run workflow**，选择 `main`，留空 `upstream_url`，勾选 `rollback` 并运行。工作流从 Git 取上一次主订阅，复核留存资产，按当前域名重新生成依赖并发布。检查运行摘要和门店原地址。下一次定时同步仍会尝试上游，若需持续停留在旧版，可暂时停用该工作流。
