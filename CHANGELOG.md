# 更新日志

本文件记录 **Chuni B50 Studio** 的版本变更（基于原版 `chu-gen-videob30` v1.2.6b 重构并更名）。

## [0.2.0] - 2026-12-19

### 新增功能
- **YouTube Cookie 支持**：设置页新增浏览器 Cookie 选择（Chrome／Edge／Firefox／Brave）与 cookies.txt 上传／路径配置，上传文件自动保存至 `cred_datas/youtube_cookies.txt`（上限 2 MB），并提供导出指引；`cookies.txt` 优先于浏览器 Cookie。
- **下载进度反馈**：Bilibili 下载改为流式进度条（速度／ETA／已下载大小），音视频并行下载；yt-dlp 下载显示进度与开始日志。
- **准备页失败诊断**：卡片与影片任务的逐首失败原因写入 manifest，准备页汇总显示常见失败原因，逐首清单与检视器可查看上次失败详情。
- **`Other_*` 小卡影片补齐**：批量准备会将尚未就绪的 `Other_*` 自定义小卡纳入影片搜索／下载，并在完成后回填 `video_configs` 的影片路径。

### 改进与修复
- 下载并发默认值由 4 调整为 1，降低触发平台风控的概率（设置页文案同步）。
- 修复准备页套用模板或批量任务完成后刷新冲突、逐首清单未正确重建的问题。
- 修正 mmj 成绩板中 SUN／SUN+ 版本 Logo 的视觉比例，避免放射光晕导致中心字样过小。
- 设置页曲库状态的 INT／JP 上游信息简化为更新时间，不再拼接镜像来源／版本／曲目数。

### 重构／依赖与仓库瘦身
- 移除 `pytubefix` 与 `nodejs_wheel`，YouTube 搜索、下载及手动贴链接下载统一走 yt-dlp；旧 `youtube` 设置自动兼容映射到 yt-dlp。JS 运行时优先读取项目根目录的 `qjs.exe`（QuickJS-ng），否则检测 PATH 中的 `node`／`deno`／`bun`／`qjs`。
- 移除旧版 `app_ui` 套件，测试统一迁移至 `ui_nicegui`。
- 准备页逐首来源模块拆分为数据／清单／检视器三层。
- 清理仓库内受版本控制的 mmj 曲绘缓存、旧 PDF、md_res 截图、Caddy／Tailscale 远程启动脚本与旧 Node 脚本；删除未使用的 Noto Sans CJK 字体（约 33 MB）。
- 扩充 `.gitignore`，忽略本地交接／规格文件与测试调试残留。

### 文档与打包体验
- README 精简重写，修正项目归属（直接分叉自 MetallicAllex/chu-gen-videob30 v1.2.6b，最上游为 Nick-bit233/mai-gen-videob50），移除香港 OSS 镜像与内部模板代号表述，不再将 v1.2.6b 已有的 OAuth／FFmpeg 能力列为本分支新增。
- 补充 Windows 整合包说明（内置 Python 3.13、FFmpeg、QuickJS-ng）与 QuickJS-ng 要求，以及 `winget install Gyan.FFmpeg` 安装命令。
- `start.bat` 优先使用随包 `python\python.exe`，其次 `.venv`，最后回退系统 Python。

## [0.1.0] - 2026-12-17

### 新增
- **全新 NiceGUI 五页工作台**：完整替代旧版 Streamlit，提供「存档 → 准备 → 剪辑 → 导出 ＋ 设置」流程，内置深浅色主题、SVG 品牌 Logo 与简体／繁体双语切换。
- **NLE 多轨时间轴与即时预览**：支持拖拽修剪入出点、分段评论、音频波形、前景贴图拖放缩放与 Program 监视器即时预览。
- **片头／片尾可视化模板**：剪辑页新增独立「模板」页签与 PR 风格 16:9 缩图卡片选单，内置 5 套模板（成分表双栏对照、曲绘墙、玩家总览卡、致谢清单、行内嵌图段落），支持三服曲库曲绘与本地去背图混用。
- **在线曲库与多服定数**：支持 CN／INT／JP 三服定数同步与 Mate／Mate PLUS 动态版本 Logo；新增 `mmj` 平面成绩板模板。
- **准备页候选检索**：新增「只搜候选（不下载）」、右侧二选一换源（附预览外链）与跨平台缓存修复。
- **独立 CLI 与测试分层**：`core/` 纯业务层与界面解耦，提供 `cli.py` 命令列与自动化单元测试／架构守门检查。

### 改进与修复
- OAuth 授权回调页支持深色模式与自动跳回工作台。
- 校准 `default`／`init` 模板透明通道、评论框与视频框边距，`Other_*` 自定义小卡纳入批量重画。
- 清理过时文档与默认配置，完善 `.gitignore`。
