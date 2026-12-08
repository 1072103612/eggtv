# 蛋壳影院

简单好用的 TVBox 片源同步工具。

## 这是什么

蛋壳影院帮你把上游片源同步到 GitHub，提供稳定、快速、多 CDN 镜像的影视配置。

- 一主一副两套配置，互为备份
- 多 CDN 镜像，访问更稳定
- 自动清洗，无需手动管理

蛋壳定制电视 APP 的订阅地址和首页默认片源，可通过 [`app_control.json`](app_control.json) 远程管理，操作见 [总控说明](APP_CONTROL.md)。该功能需安装包含总控支持的定制客户端；目前尚无编译通过的定制 APK。

## 在影院电脑自动检测电影播放

本地工具使用现有雷电模拟器中的 FongMi“影视”应用，每周一北京时间04:00抽查具体影片，并按复测结果删除、恢复片源。日常运行不调用AI。Windows桌面入口名为“蛋壳影院自动测速”；详细操作和检测边界见 [使用说明](PLAYBACK_README.md)。

健康记录保存在 `playback_health.json`，云端同步也读取它，避免上游刷新带回差源。`playback_candidates_tvbox.json` 保留完整检测候选；人工永久屏蔽不参与自动恢复。主配置按用户要求使用独播影视作为首页，仍显示为“欢迎来到蛋壳影院”；独播独立入口继续保留；副配置首页继续使用电影天堂的普通 JSON 接口。原来的首页标识保持不变，兼容旧电视保存的选择。豆瓣脚本作为另一个独立入口保留，其客户端兼容性仍待确认。

## 文件说明

| 文件 | 说明 |
|------|------|
| `tvbox_config.json` | 主配置 |
| `jsm_backup.json` | 副配置 |
| `mirrors.json` | CDN 镜像列表 |
| `jar/tvbox_spider.jar` | 主配置的播放工具 |
| `jar/jsm_spider.jar` | 副配置的播放工具 |
| `sync_report.md` / `sync_report.json` | 同步报告（含候补来源及更新失败原因） |
| `speed_report.html` / `speed_report.json` | 可直接查看的测速报告和详细数据 |
| `search_health_tvbox.json` / `search_health_jsm.json` | 使用实际片名检查搜索接口的结果及搜索暂停原因 |
| `tvbox_config_local.json` / `jar/spider.jar` | 历史本地配置和工具，不属于自动维护的两套发布配置 |

## 快速使用

### 同步片源

主、副配置均以 `https://raw.githubusercontent.com/qist/tvbox/master/jsm.json` 为首选上游，jsDelivr 为同一来源的候补镜像；旧 IP 上游已停用。这是两套不同过滤规则的菜单，不代表两个独立片源供应方。同步报告会记录首选来源、实际来源和候补切换前的失败原因。

```bash
python3 tools/eggtv_sync.py sync --all --push
```

这会：
1. 抓取上游片源
2. 按规则清洗（过滤不需要的站点）
3. 修正配套脚本、规则文件的相对地址，并检查这些文件能否读取
4. 为主、副配置分别下载和校验播放工具，确认包含所需站点功能
5. 所有检查通过后更新配置，生成 CDN 地址和报告，再提交推送

每次同步会用两个不同片名检查普通 JSON/XML 搜索接口。明确返回“不支持搜索”，或重复返回同一份无关列表的源，暂停参与聚合搜索但保留浏览入口；每轮仍检查上游原始接口，确认恢复后重新开启搜索。超时、访问失败、没有匹配测试片名不会单独导致停用。之前已确认暂停的接口遇到临时网络失败时保留暂停状态，避免错误恢复。JS/Python 和播放工具内的源仍需要在电视上实测。

自动发布先校验本地配置、旧订阅入口、工具和脚本，再推送。推送遇到 GitHub 临时服务器错误会有限重试；不会强推覆盖其他提交。发布后等待并检查原订阅地址和每个关键文件的内容，未取得本次正确文件就报错。某套上游失败时保留其旧配置，其他通过校验的更新仍发布，同时任务报告该失败。报告保留为 Actions 附件。

主配置的首选来源不可用或配套工具不完整时，会尝试整套候补来源，不会借用另一套配置的工具拼接。某套配置的所有来源都失败时保留它原来的文件，另一套配置可以继续更新。只有一套来源实际可用时，主、副菜单可能暂时来自同一个来源；工具仍分别保存，避免后续更新互相覆盖。

### 查看健康状态

```bash
python3 tools/eggtv_sync.py health
```

这会检查上游配置及其播放工具、各镜像是否更新、已发布工具的校验值、站点需要的脚本和规则文件。检查通过只说明这些文件有效、可读取；是否能搜索到影片、是否能正常播放，仍需在影院电视上试播。

查看不落盘的完整同步预览：

```bash
python3 tools/eggtv_sync.py --no-proxy sync --all --dry-run
```

### 手动触发同步

GitHub Actions 每 6 小时自动同步一次；主分支修改上游配置或同步脚本后也会立即同步，生成文件的提交不会重复触发。也可手动触发：

1. 进入 https://github.com/1072103612/eggtv/actions/workflows/sync-sources.yml
2. 点击 "Run workflow"

### 查看片源测速

打开 [片源测速报告](https://1072103612.github.io/eggtv/speed_report.html)，可看到哪些地址能读取、响应时间、成功次数，以及此次响应最快的配置线路。每次定时同步后会自动测速并更新报告。

报告分别检查配置线路、上游片源及工具、直接影片列表接口、站点入口和配套脚本。每个地址默认测两次，按成功率及响应时间的中位数排序。播放工具文件还显示下载速度；它不是影片缓冲速度。测速不会自动删除站点或调整电视菜单排序。

测速在自动发布并核验后运行。原订阅地址、播放工具或配套脚本检查失败时命令返回失败，报告也明确标红；可选镜像和第三方影片站的失败单独记录。报告另列实际搜索接口检查，避免把“影片列表能打开”误认为“可以按片名搜索”。

**云端报告来自 GitHub 运行机器，仅供参考。** 如需判断影院网络里的体验，可在连接影院网络的电脑运行：

```bash
python3 tools/eggtv_sync.py --no-proxy speedtest --location "影院网络"
```

完成后直接打开本地 `speed_report.html`。只测主配置、调整次数及等待时间：

```bash
python3 tools/eggtv_sync.py --no-proxy speedtest tvbox --samples 3 --timeout 10
```

有些入口由电视客户端的播放工具访问，没有可直接测量的地址，会单列为“需要在电视上实测”，不会当作测速失败。测速成功不能证明电影能播放。

## 片源规则

### 保留的
- 电影、电视剧、综艺、纪录片
- 磁力搜索站
- 官方影视源（爱奇艺、腾讯、优酷等）

### 移除的
- 动漫、二次元
- 名称含软件、应用、扫码等关键词的入口（普通影视 APP 入口保留）
- 4K、8K 站点
- 儿童教育类
- 哔哩相关（戏曲、小品等）
- 音乐、小说、直播类
- 搜索、网盘类

规则在 `eggtv_sync.json` 中配置，可随时修改。过滤依据是站点名称，不判断影片实际内容；重复站点标识只保留第一项。儿童、网盘、音乐、体育等关键词对两套配置都生效，直播列表也不发布。

主配置保留 `drpy_js_豆瓣` 首页标识，后台使用独播影视的 `csp_Duboku` 爬虫，独播独立入口继续保留；欢迎名称和原订阅地址保持不变。豆瓣通过精确的关键词豁免保留在菜单中，暂不作为默认首页。Node 模块加载和解析函数测试不代表已通过 FongMi 实际爬虫协议验证。“新闪雷”仍保持永久屏蔽。

## 客户端配置

### 主配置地址
```
https://1072103612.github.io/eggtv/tvbox_config.json
```

### 备用地址（任选其一）
```
https://cdn.jsdelivr.net/gh/1072103612/eggtv@main/tvbox_config.json
https://raw.githubusercontent.com/1072103612/eggtv/main/tvbox_config.json
```

> ⚠️ `raw.githubusercontent.com` 在国内间歇性被墙，优先使用主配置地址（GitHub Pages）或 jsDelivr 备用地址。

主、副配置的原订阅地址继续有效。播放工具和 GitHub 配套脚本随同步保存到本仓库，由同一 GitHub Pages 站点提供，不再依赖第三方 GitHub 代理。文件使用内容校验值命名，避免客户端混用缓存；下载或校验失败时保留旧配置。

豆瓣使用的 drpy 引擎按 [上游 issue #129](https://github.com/qist/tvbox/issues/129) 补充旧版 `pdfh/pdfa/pd` 解析接口。兼容层使用固定版本的 Cheerio；引擎的 ES 模块间接依赖一同打包、校验并发布，后续自动同步继续保留修复。

### 网络不稳定时的完整备用线路

若配置地址时快时慢或一直加载，可在 TVBox 的配置设置中改用以下完整备用地址：

```text
https://cdn.jsdelivr.net/gh/1072103612/eggtv@main/tvbox_config.json
```

备用地址切换配置文件的下载线路；播放工具及脚本仍从蛋壳 GitHub Pages 获取。旧的 `_proxy.json`、`_cdn.json` 文件保持兼容，内容与主配置一致。第三方影片站及其接口不改写；云端接口测速只供参考，实际搜索和播放仍需在电视上验证。

### 副配置地址
```
https://1072103612.github.io/eggtv/jsm_backup.json
```

## 代理设置

脚本默认使用本地代理 `http://127.0.0.1:7890`。

如需临时关闭：
```bash
python3 tools/eggtv_sync.py --no-proxy sync --all
```

如需临时更换代理：
```bash
python3 tools/eggtv_sync.py --proxy 'http://127.0.0.1:7891' sync --all
```

## 常见问题

### 源挂了打不开？
GitHub Actions 每 6 小时自动重试。如果上游长时间不可用，可能需要更换上游。

### spider.jar 是什么？
播放工具，帮助客户端读取不同站点和搜索影片。主、副配置分别使用 `tvbox_spider.jar` 和 `jsm_spider.jar`，会自动下载更新；文件损坏或与站点不匹配时不会直接发布。

### CDN 镜像是什么？
同一份配置的多条访问路径，保存在 `mirrors.json`。客户端是否自动切换取决于客户端功能；不支持时可手动改用备用配置地址。镜像有缓存，可能比 GitHub Pages 晚更新。

## 技术说明

- Python 3，无第三方 Python 依赖；系统需有 `curl`，提交推送还需 `git`
- 配置文件：`eggtv_sync.json`
- 同步脚本：`tools/eggtv_sync.py`
- 验证更新保护：`python3 -m unittest discover -s tests -v`
