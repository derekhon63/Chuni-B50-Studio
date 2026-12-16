# Chuni B50 Studio

把 CHUNITHM 的 Best 30 / New 20（合称 B50）成绩做成展示视频的本地工具。项目源自
[chu-gen-videob30](https://github.com/Nick-bit233/chu-gen-videob30) 的 **v1.2.6b**，其上游为
[mai-gen-videob50](https://github.com/Nick-bit233/mai-gen-videob50)（MIT）。

本分支在原版基础上做了整体重构：业务逻辑收拢到纯 Python 的 `core/`，保留可独立运行的
`cli.py`，界面从 Streamlit 换成 NiceGUI 五页工作台，并补齐 NLE 时间轴、片头／片尾可视化模板、
曲库镜像同步、简繁双语与更完整的下载／缓存流程。

---

## 本分支新增与改进（对比原版 v1.2.6b）

原版 v1.2.6b 是 Streamlit 多页应用，依赖 `streamlit`、`flask`、`moviepy`、
`opencv-python`、`quadrants`（GPU 渲染）等；本分支已移除这些依赖，改为 CPU 的 FFmpeg 管线，
并把界面、业务、数据三层明确拆开。

### 1. 界面框架与工作台

- **Streamlit → NiceGUI**：使用 NiceGUI（底层 FastAPI + Quasar）实现统一的五页工作台
  `/save`、`/prepare`、`/edit`、`/export`、`/settings`，`/` 自动跳转到 `/save`。
- **统一外壳**：`ui_nicegui/shell.py` 提供左侧流程导航（带各阶段状态徽章）、底部活动记录条、
  浅色／深色／跟随系统三态主题与移动端折叠菜单。
- **全局长任务处理**：卡片、素材下载、镜像同步、渲染等耗时操作统一走
  `ui_nicegui/widgets.py` 的 `run_task`（`run.io_bound`），进度写入 `save_manifest.json` 的
  `run` 字段，由界面读取；错误会进入活动记录并在页面上提示。
- **内置 HTTP 路由**：`/media`（支持 Range／HEAD，供视频与图片预览）、`/api/edit/*`
  （时间轴/文案/样式事件与波形）、`/api/preview/frame`、`/api/player/payload`、
  `/api/theme/preview`，不额外监听端口。
- `app_ui/` 是上一版 NiceGUI 界面的对照保留，当前入口 `app.py` 加载的是 `ui_nicegui/`。

### 2. 架构分层、CLI 与测试

- **分层边界**：`core/` 为纯 Python 业务／数据层，禁止 import 任何 UI 框架；`cli.py` 不依赖
  UI 也能跑完整流程；`ui_nicegui/` 只负责版面、事件与 HTTP 适配，不做直接文件 I/O、不调用
  `subprocess`／`yt_dlp`／`shutil`／`pathlib`（由 `tests/test_ui_structure.py` 与
  `tests/test_no_ui_imports.py` 守卫）。
- **全流程 CLI**：`doctor`、`saves`、`save`、`prepare`、`timeline`、`preview`、`export`、
  `settings` 均可在命令列独立执行，适合脚本化与排错。
- **测试覆盖**：`tests/` 下共 37 个测试模块，包含核心契约、存档状态、时间轴与剪辑操作、
  准备／导出编排、预览与媒体 Range、音频响度、曲库镜像合并、OPED 模板、简繁 i18n、
  UI 结构与分层守门测试。

### 3. NLE 时间轴与即时预览

把原版时间轴／播放器重做成 NiceGUI 工作台里的交互式 NLE：

- **时间轴编辑**（`web/components/timeline.js` + `core/timeline_commands.py`）：
  片头 `intro`／正片 `main`／片尾 `ending` 三轨；点选、拖曳换位、拖边缘调时长、
  在播放头位置用「剪开」把视频与评论切成两段、删除片段；A1 轨使用 FFmpeg 分析出的真实 dB
  波形（落盘缓存，见 `core/audio_waveform.py`）。
- **Program 监视器**：服务端 `core/preview.py` 合成当前帧经 `/api/preview/frame` 输出 JPEG；
  `web/components/player.js` 叠加 still／video／text／overlays 图层，支持选段预览、播放控制、
  入出点、贴图拖移与四角等比缩放，位置可写回存档；时间轴事件走 `/api/edit/event`，
  选段变化以 0.6 秒轮询同步到监视器标题与检查器，舞台元素不重复重建。
- **右侧检查器四个页签**：
  - 评论与分段：富文本编辑、约 0.3 秒自动保存、拆段／删段、贴图图层；
  - 样式：逐项调整当前段的文字与画面样式；
- 素材库：插入存档曲目／过渡视频／B30 模板卡／旧卡，管理已插入素材与背景下载状态；
  - 模板：片头／片尾专用可视化模板（见下一节）。
- 已插入时间轴的素材会与 ② 准备的素材状态同步，背景下载完成后有通知提醒。

### 4. 片头／片尾可视化模板

在 `core/oped_templates.py` 新增 5 套片头／片尾可视化模板，并在 ③ 剪辑的「模板」页签提供
PR 风格的视觉预览缩略图网格，点选即写入 `video_configs.json` 并刷新监视器：

| 模板标识 | 用途 |
|---|---|
| `two_col_showcase` | 成分表／双栏对照 |
| `jacket_grid` | 曲绘墙／遗珠列举 |
| `player_overview` | 玩家总览卡（可从存档预填玩家信息） |
| `credits_list` | 致谢／分组清单 |
| `inline_richtext` | 行内嵌图段落 |

每套模板支持标题／副标题／条目等多字段表单，可搜索三服曲库选取曲绘（`[song:…]`），
也支持自定义图片（`[img:…]`）；默认模板、文字内容与内联资源都保存在 `video_configs.json`
的 OPED 配置里，重新打开页面即可恢复。

### 5. 曲库镜像、多服定数与版本图标

- **自有镜像**：日服／国际服曲库、`sheet_constants.json` 与部分曲绘优先从项目自有的香港 OSS
  镜像下载，失败时回退原站；镜像地址可用环境变量 `CHUGEN_MIRROR_URL` 覆盖，状态缓存写入
  `music_datasets/` 下的状态目录。
- **日服与国际服同步**：日服曲库来源为 ChuniSupport（`chunirec_all.json`）并接入
  kichi2004 定数变动表；缺少 `meta.version` 时按发售日推断版本；上游曲库与本机旧档通过
  `merge_song_library` 增量合并，避免覆盖本机已有字段。
- **多服定数与版本**：延续三服定数字段 `level_cn`／`level_jp`／`level_int` 并兼容旧存档；
  ⑤ 设置可选定基准版本与两个对比版本，结果写入存档内的 `versions_manifest.json`。
- **动态版本图标**：成绩板按当前同步到的区服版本号选择对应版本 Logo
  （`assets/images/Base/content/versions/` 下的 CN／JP／INT 图标），缺图时退回文字缩写；
  支持多版本成绩板对比面板与 `Other_*` 卡片；曲绘优先取落雪公共 CDN，缺失时兜底官方
  CHUNITHM-NET 图床。

### 6. 简体／繁体双语

- 全站界面文案收进 `ui_nicegui/locales/zh_cn.py` 与 `ui_nicegui/locales/zh_tw.py`，由 `ui_nicegui/i18n.py`
  统一取词，默认简体中文，支持在 ⑤ 设置切换繁体中文，切换后页面重载生效。
- 前端时间轴／播放器的提示文字也通过 `window.__chugenI18n` 注入；语言与主题偏好持久化到
  `global_config.yaml` 的 `ui` 区块（`ui.language`、`ui.theme_mode`）。
- 测试覆盖简繁词条完整性与地区术语统一。

### 7. 存档、下载与缓存流程改进

- **① 存档分流**：左侧存档列表显示玩家／存档号／区服／查分器／创建时间，支持切换、打开
  文件夹与二次确认删除；右侧先选区服再显示对应入口：
  - 国服：水鱼 OAuth 授权、候选池抓取（B30+N20／B30／全曲全抓三选一）；
  - 国际服／日服：上传 CHUNITHM-NET 导出的 JSON；
  - 其他：上传 CSV 或直接贴成绩（按日服定数计算 rating）。
  建档成功自动切换到新存档。
- **② 准备拆分为搜索与下载**：新增「只搜候选（不下载）」步骤，逐首来源确认提供
  「选候选／直接贴链接」两种切换，候选带评分排序与外链预览；支持套用候选、贴
  YouTube／Bilibili 链接由 `core/video_source_ops.py` 下载、指定本机文件、单首重画卡片，
  并能识别其他平台已缓存的同曲视频。
- **下载器设置进入 ⑤ 设置**：新增「视频下载器」分类，可选 Bilibili 或 YouTube（yt-dlp）。
  - Bilibili：支持二维码登录、凭证状态检查／退出登录、代理、搜索与下载并发、请求间隔；
  - YouTube：使用 yt-dlp（免 OAuth／PO Token／API Key），旧的 `youtube`（pytubefix）设置会
    自动映射为 yt-dlp。
  - 代理地址自动补齐 `http://` 前缀；Bilibili 凭证原子写入、刷新失败处理更稳健。
- **Bilibili 下载链路**：DASH 请求带 `Range` 头避免 CDN 拒绝；支持 `backup_url` 与多镜像
  回退、Akamai／PCDN 镜像降权、失败流暂存与断点续传；临时文件按目标目录隔离，不再切换
  进程 cwd。
- **下载缓存索引**：`cache/video_cache_index.json` 记录来源视频 ID 与分 P，区分
  `cached`／`stale`／`cached_other`／`local_ok`／`local_missing`／`none`，换源或跨平台命中时
  能给出明确状态。

### 8. 导出与音画处理

- **纯 CPU FFmpeg 管线**：`core/export_ops.py` 编排「烘焙底图／卡片 → 逐段渲染 → 拼接」，
  `core/render_cpu.py` 复用 FFmpeg；GPU 的 `quadrants` 路径已移除。按内容指纹跳过未变化的
  产物，转场烘焙在片段内。
- **视频导出设置**：⑤ 设置的「视频导出设置」可配置编码器、码率、转场开关与时长、背景亮度，
  以及 EBU R128 响度均衡（开关、目标 I／TP／LRA）；响度对齐采用 2-pass FFmpeg
  `loudnorm`（`linear=true`），取代旧版 RMS 增益。
- **④ 导出页**：显示逐段计划统计（总段数／可沿用／待渲染／缺档／预估时长）、输出分辨率、
  按状态筛选片段，支持烘焙、渲染、拼接与一键出片，并在结果卡提供输出目录打开按钮。
- **危险区域**：删除剪辑配置、清除下载、重指卡片路径等破坏性操作集中在 ③ 的进阶／危险区，
  均带二次确认。

---

## 主要功能与使用流程

```text
① 存档 → ② 准备 → ③ 剪辑 → ④ 导出
                  ↑
             ⑤ 设置（全局工具）
```

### ① 存档（`/save`）

左侧管理本机存档：列表展示玩家、存档号、区服、查分器与创建时间，可切换当前存档、打开存档
文件夹或删除。右侧按区服建档：国服走水鱼 OAuth 授权并抓取候选池（落雪 OAuth 目前暂停，见
「注意事项」），国际服／日服上传 CHUNITHM-NET JSON，其他区服上传 CSV 或粘贴成绩文本。
建档完成后自动切换到新存档，供后续步骤使用。

### ② 准备（`/prepare`）

- 选择或套用模板，打开成绩编辑面板修改 B50 分数，打开进阶样式编辑弹窗；
- 一键产出：按每首现状补画卡片、下载谱面视频，也可只生成卡片、只下载视频、只搜候选、
  只重跑失败项，支持强制重画与进度显示；
- 逐首来源确认：筛选（全部／缺卡片／缺视频／无来源／已完成）与搜索，右侧查看器可套用候选、
  贴入 YouTube／Bilibili 链接、指定本机文件或重画卡片，并展示问题清单。

### ③ 剪辑（`/edit`）

页面由顶部状态条、B50 版本切换（存在多版本时显示）、左侧 Program 监视器、右侧检查器
（评论与贴图／样式／素材库／模板）和底部多轨时间轴组成。所有剪辑操作即时写回
`video_configs.json` 并自动保存；可在时间轴上选段、换位、调时长、剪开或删除，也可通过
「素材库」插入曲目、过渡视频或模板卡片。

### ④ 导出（`/export`）

先查看计划统计与逐段状态，必要时调整输出分辨率；然后执行烘焙、渲染、拼接或一键出片。
更细的编码／码率／转场／亮度／响度参数在 ⑤ 设置的「视频导出设置」中调整，页面上的
「高级导出设置」按钮会直接跳转到对应分类。

### ⑤ 设置（`/settings`）

分类包括：常规设置（主题与简体／繁体）、视频下载器、曲库与数据、模板与样式、视频导出设置、
版本与定数、逐首来源、素材重新生成、查分器登录、关于。可执行曲库强制更新／仅更新日服、
切换模板、版本定数比较、查看逐首来源、重画成绩板、水鱼 OAuth 授权／退出登录以及查看数据位置。

### 命令列（不需要 UI）

```powershell
$env:PYTHONIOENCODING='utf-8'

.venv\Scripts\python.exe cli.py doctor
.venv\Scripts\python.exe cli.py saves list

.venv\Scripts\python.exe cli.py save sources
.venv\Scripts\python.exe cli.py save create --user player --source monkey --file all_records_raw.json

.venv\Scripts\python.exe cli.py prepare plan --save latest
.venv\Scripts\python.exe cli.py prepare cards --save latest --limit 2

.venv\Scripts\python.exe cli.py timeline summary --save latest
.venv\Scripts\python.exe cli.py preview --save latest --section main --index 0 --out _tmp\frame.jpg

.venv\Scripts\python.exe cli.py export plan --save latest
.venv\Scripts\python.exe cli.py export all --save latest

.venv\Scripts\python.exe cli.py settings show
.venv\Scripts\python.exe cli.py settings videos list --save latest --missing-only
```

`--save` 接受「玩家／存档号」组合、单独的存档号或 `latest`。

---

## 安装与启动

### 环境要求

- Python 3.13（仓库 `.python-version` 为 `3.13.15`）；
- FFmpeg 与 ffprobe（会依序在运行目录、项目根目录、`PATH` 中查找，见 `core/ffmpeg.py`）。

### 安装依赖

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

仓库另附 `requirements.lock.txt`（锁定版本），需要可复现环境时改用它：

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
```

### 启动界面

Windows 下可直接双击根目录的 `start.bat`。它会优先使用 `.venv` 的 Python（不存在时退回
`python`），默认设置 `CHUGEN_PORT=8080`、`CHUGEN_SHOW=1`；若未设定 `CHUGEN_DATA_ROOT` 且
存在 `_data` 目录，则把它设为 `CHUGEN_DATA_ROOT`，然后启动 `app.py` 并自动打开浏览器；
关闭窗口即停止服务。

手动启动：

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe app.py
```

浏览器打开 `http://127.0.0.1:8080/save`。可用环境变量：`CHUGEN_HOST`（默认 `127.0.0.1`）、
`CHUGEN_PORT`（默认 `8080`）、`CHUGEN_SHOW=1`（自动打开浏览器）、`CHUGEN_DATA_ROOT`（数据根）。

### 数据根

存档、视频、曲库等数据都从「数据根」解析，优先级为：
环境变量 `CHUGEN_DATA_ROOT` → `global_config.yaml` 的 `DATA_ROOT` → 项目根。开发时可将
数据复制到 `_data/` 并设置 `CHUGEN_DATA_ROOT`，避免写入外部只读数据目录：

```powershell
$env:CHUGEN_DATA_ROOT=(Resolve-Path _data).Path
.venv\Scripts\python.exe app.py
```

### 运行测试

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe -m unittest discover tests
```

测试中包含架构守门：`core/` 与 `cli.py` 禁止 import UI 框架，全仓禁止 import `streamlit`，
`ui_nicegui/` 的结构与页面规模也受检查。

---

## 项目结构概览与注意事项

```text
app.py                  NiceGUI 入口：路由、API 注册、五页注册
start.bat               Windows 一键启动脚本
cli.py                  命令列入口：doctor/saves/save/prepare/timeline/preview/export/settings
core/                   纯 Python 业务／数据层（存档、抓取、镜像、卡片、时间轴、预览、渲染）
ui_nicegui/             NiceGUI 工作台：shell、widgets、pages、HTTP API、i18n、oauth
web/components/         时间轴、播放器、富文本前端资产（timeline/player/rich_text）
tests/                  37 个测试模块（契约测试 + 分层/结构守门）
app_ui/                 上一版界面，保留对照；当前入口不使用
assets/                 字体、底图、主题、音效等程序素材
docs/                   交接与设计文档
requirements.txt        运行依赖
requirements.lock.txt   锁定依赖版本
global_config.yaml      全局设置（数据根、下载器、渲染、UI 偏好等）
LICENSE                 MIT 授权
```

运行期目录多数已在 `.gitignore` 中忽略，不随仓库分发：数据根下的 `b30_datas/`（存档与产物）、
`music_datasets/`（曲库与状态）、`videos/`（下载与临时视频），项目根下的 `cred_datas/`
（OAuth 令牌与下载器凭证），以及 `cache/`（下载缓存索引等）、`_data/`（开发用数据根）、
`_tmp/`（临时文件）。

### 注意事项

- **国服 OAuth 现况**：水鱼 OAuth 正常可用（scope `chunithm.records.read`）；落雪（lxns）
  OAuth 目前**暂停启用**，客户端 ID 已在代码中留空，界面显示禁用项「落雪 lxns（TODO·待补
  API）」。要恢复落雪支持，需先补齐其 OAuth／API 配置后再开放入口。令牌与凭证只保存在本机
  `cred_datas/`，该目录不入版本库。
- **设置文件**：`global_config.yaml` 保存数据根、代理、下载器、渲染与响度参数，以及
`ui.language`／`ui.theme_mode`。其中可能含本机代理地址等个人设置，公开分享或提交前请自行
  检查；`cred_datas/` 下的令牌与凭证请勿外传。
- **素材与缓存**：游戏曲绘、封面、字体等素材不随仓库分发；`assets/images/Base/content/versions/`
  下的版本 Logo 也被忽略，缺少时成绩板会退回文字缩写。曲库与下载缓存由程序按需同步／写入，
  清理 `videos/`、`cache/` 前请确认可重新下载。
- **只读旧数据**：若 `DATA_ROOT` 指向旧仓库或冻结副本，请只在其上读取；建档、下载或渲染请改用
  可写的 `_data/` 或独立副本。
- **旧界面**：`app_ui/` 仅为历史对照保留，功能与样式不再与 `ui_nicegui/` 同步。

---

## 致谢与授权

- 原版项目：[chu-gen-videob30](https://github.com/Nick-bit233/chu-gen-videob30)（v1.2.6b）；
  上游项目：[mai-gen-videob50](https://github.com/Nick-bit233/mai-gen-videob50)。
- 开源依赖：NiceGUI、FastAPI、FFmpeg、Pillow、numpy、yt-dlp、bilibili-api-python、
  httpx、pyyaml、pandas、jieba、pilmoji、qrcode 等（详见 `requirements.txt`）。
- 数据与素材来源：水鱼查分器、落雪查分器、CHUNITHM-NET、ChuniSupport、kichi2004、
  Bilibili、YouTube，以及项目自有的香港 OSS 曲库镜像。
- 授权：MIT，原始版权归 Nickbit & MetallicAllex 所有，详见 `LICENSE`。游戏内曲绘、封面、
  字体等素材版权归原权利方所有，本仓库不随包分发。
