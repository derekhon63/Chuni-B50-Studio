# Chuni B50 Studio

面向 CHUNITHM（中二节奏）玩家的本地 B50 成绩视频制作工具。  
基于 [chu-gen-videob30](https://github.com/MetallicAllex/chu-gen-videob30)（v1.2.6b）重构，将原 Streamlit 脚本改为 NiceGUI 本地工作台，并把核心逻辑拆分到独立的 `core/` 与 `cli.py`。

## 对比原版（v1.2.6b）的主要改动

- **界面与架构**：移除 Streamlit，改为 NiceGUI 五页流程（存档 → 准备 → 剪辑 → 导出 ＋ 设置），支持深浅色与简／繁切换；业务层与界面分离，可单独通过 `cli.py` 运行和单测。
- **时间轴与预览**：剪辑页改为多轨时间轴＋音轨波形＋单帧预览，支持直接拖入出点、分段写评论和调整前景贴图位置／缩放。
- **片头／片尾模板**：内置 5 套图文模板（成分表、曲绘墙、玩家总览、致谢清单、行内嵌图），支持混用三服曲绘与本地图片。
- **曲库与准备页**：支持 CN／INT／JP 三服定数同步、Mate／Mate PLUS 版本 Logo 与 `mmj` 成绩板；抓片支持「只搜候选不下载」与单曲换源。

---

## 四步使用流程

1. **① 存档（`/save`）**：国服通过水鱼／落雪 OAuth 授权拉取候选池，国际服／日服上传 CHUNITHM-NET JSON，或手动上传 CSV／粘贴文本建档。
2. **② 准备（`/prepare`）**：挑选成绩板模板（`default`／`init`／`mmj`）、按需编辑分数与样式，一键批量画卡并下载 Bilibili／YouTube 谱面视频（支持只搜候选与单曲换源）。
3. **③ 剪辑（`/edit`）**：在时间轴上调整片头／主轨／片尾顺序与入出点，右侧按需编写评论、叠放贴图，或在「模板」页签套用片头／片尾图文模板并即时预览。
4. **④ 导出（`/export`）**：查看变更计划，增量渲染片段并合成为最终 1080p MP4 视频。

> 常用参数（数据根、代理、下载器账号、渲染与响度设置、语言与主题）统一在 **设置（`/settings`）** 中管理。

---

## 快速开始

### 方式一：Windows 整合包（推荐）

从 Releases 下载 Windows 整合包（ZIP），解压后直接双击 `start.bat` 即可启动（已内置 Python 3.13、FFmpeg 与 QuickJS-ng，无需额外配置环境）。

### 方式二：从源码运行

#### 环境要求

- **Python 3.13**
- **FFmpeg / ffprobe**（放在项目根目录或加入系统 `PATH`；Windows 可在 PowerShell 运行：）

```powershell
winget install Gyan.FFmpeg
```

- **JS 运行时（仅下载 YouTube 时需要）**：`yt-dlp` 下载 YouTube 谱面需配合外部 JS 运行时。程序会优先读取项目根目录的 `qjs.exe`（[QuickJS-ng](https://github.com/quickjs-ng/quickjs)），未找到时自动检测系统 `PATH` 中的 `node`、`deno`、`bun` 或 `qjs`；仅使用 Bilibili 下载时无需安装。

#### 安装依赖

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

需要严格锁定依赖版本时，可使用 `requirements.lock.txt`。

#### 启动工作台

- **Windows 一键启动**：直接双击根目录 `start.bat`（优先启用内置 `python\python.exe`，否则自动启用 `.venv` 并打开浏览器）。
- **命令行启动**：

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe app.py
```

启动后访问 `http://127.0.0.1:8080/save`。常用环境变量：`CHUGEN_PORT`（默认 `8080`）、`CHUGEN_SHOW=1`（自动开浏览器）、`CHUGEN_DATA_ROOT`（指定数据目录）。

#### 命令行与测试（可选）

```powershell
# 查看 CLI 子命令（不启动 UI）
.venv\Scripts\python.exe cli.py --help

# 运行单元测试与架构守门检查
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe -m unittest discover tests
```

---

## 目录结构

```text
app.py                  NiceGUI 主入口
start.bat               Windows 一键启动脚本
cli.py                  纯命令行工具入口
core/                   纯 Python 业务与渲染层（无 UI 依赖）
ui_nicegui/             NiceGUI 工作台页面、API、i18n 与 OAuth 回调
web/components/         时间轴、播放器与富文本前端组件
assets/                 主题配置、字体、底图与图标素材
tests/                  单元测试与分层／UI 结构守门
```

---

## 注意事项

- **国服 OAuth**：水鱼与落雪均采用 PKCE 公开客户端授权，本地回调地址为 `http://localhost:8599`；令牌仅存于本地 `cred_datas/`（不入版本库）。
- **个人配置**：`global_config.yaml` 记录代理、下载器与路径设置，公开分享或提交前请勿包含个人敏感信息。
- **版权素材**：游戏曲绘、封面与部分版本 Logo 不随仓库分发，运行时按需缓存于本地。

---

## 致谢与授权

- **最上游项目**：[mai-gen-videob50](https://github.com/Nick-bit233/mai-gen-videob50)（奠定了 B50 成绩视频生成的基础架构、数据拉取、成绩板与核心工作流）。
- **直接分叉来源**：[chu-gen-videob30](https://github.com/MetallicAllex/chu-gen-videob30)（v1.2.6b，由 [〖天蓝〗](https://github.com/MetallicAllex) 维护的中二节奏分支，引入了基于 FFmpeg 的视频渲染方案）。
- **开源生态与社区**：感谢 NiceGUI、FFmpeg、yt-dlp、QuickJS-ng、bilibili-api-python，以及水鱼查分器、落雪查分器、ChuniSupport 与社区谱面录制者。
- **开源协议**：本项目采用 **MIT License**（详见 `LICENSE`）；游戏内曲绘与字体版权归原权利方所有。
