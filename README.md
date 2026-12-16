# Chuni B50 Studio

面向 **CHUNITHM（中二节奏）** 玩家的本地 B50 成绩视频制作工作台。  
本仓库基于原版 [chu-gen-videob30](https://github.com/Nick-bit233/chu-gen-videob30)（v1.2.6b）持续演进，现已从早期 Streamlit 脚本全面重构为 **NiceGUI 现代剪辑工作台**。

---

## 本分支新增与改进（对比原版 v1.2.6b）

| 模块 | 本分支新增／改进内容 |
| --- | --- |
| **全新工作台** | 彻底移除 Streamlit，改用 **NiceGUI** 五页工作流（存档 → 准备 → 剪辑 → 导出 ＋ 设置）；内置**深浅色主题**、SVG 品牌 Logo 与**简体／繁体双语**切换。 |
| **NLE 时间轴与即时预览** | 剪辑页新增类剪映／PR 的多轨时间轴、波形条与 Program 监视器：支持拖拽修剪入出点、分段评论、前景贴图自由拖放缩放，所见即所得，告别盲调参数。 |
| **片头／片尾可视化模板** | 剪辑页新增独立「**模板**」页签，采用 PR 风格 16:9 缩图卡片选单，内置 **5 套模板**（成分表双栏对照、曲绘墙、玩家总览卡、致谢清单、行内嵌图段落），支持三服曲库曲绘与本地去背图片混用。 |
| **曲库镜像与多服定数** | 接入自有香港 OSS 曲库镜像，支持 CN／INT／JP 三服定数同步与 **Mate／Mate PLUS** 动态版本 Logo；新增 `mmj` 平面成绩板模板并校准 `default`／`init` 布局与透明通道。 |
| **查分器与下载体验** | 国服同时支持**水鱼**与**落雪（lxns）** PKCE 公开客户端 OAuth（回呼页支持深色模式与自动跳回）；准备页新增「**只搜候选（不下载）**」模式、预览外链与跨平台缓存修复。 |
| **导出与架构分层** | 导出改走 CPU FFmpeg 增量渲染（仅重渲变更片段）与响度均衡；业务层 `core/` 与界面彻底解耦，提供独立命令行 `cli.py` 与自动化单元测试。 |

---

## 四步使用流程

1. **① 存档（`/save`）**：国服通过水鱼／落雪 OAuth 授权拉取候选池，国际服／日服上传 CHUNITHM-NET JSON，或手动上传 CSV／粘贴文本建档。
2. **② 准备（`/prepare`）**：挑选成绩板模板（`default`／`init`／`mmj`）、按需编辑分数与样式，一键批量画卡并下载 Bilibili／YouTube 谱面视频（支持只搜候选与单曲换源）。
3. **③ 剪辑（`/edit`）**：在时间轴上调整片头／主轨／片尾顺序与入出点，右侧按需编写评论、叠放贴图，或在「模板」页签套用片头／片尾图文模板并即时预览。
4. **④ 导出（`/export`）**：查看变更计划，增量渲染片段并合成为最终 1080p MP4 视频。

> 常用参数（数据根、代理、下载器账号、渲染与响度设置、语言与主题）统一在 **设置（`/settings`）** 中管理。

---

## 快速开始

### 环境要求

- **Python 3.13**
- **FFmpeg / ffprobe**（放在项目根目录或加入系统 `PATH`）

### 安装依赖

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

需要严格锁定依赖版本时，可使用 `requirements.lock.txt`。

### 启动工作台

- **Windows 一键启动**：直接双击根目录 `start.bat`（自动启用 `.venv` 并打开浏览器）。
- **命令行启动**：

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe app.py
```

启动后访问 `http://127.0.0.1:8080/save`。常用环境变量：`CHUGEN_PORT`（默认 `8080`）、`CHUGEN_SHOW=1`（自动开浏览器）、`CHUGEN_DATA_ROOT`（指定数据目录）。

### 命令行与测试（可选）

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

- 原版项目：[chu-gen-videob30](https://github.com/Nick-bit233/chu-gen-videob30)（v1.2.6b），上游项目：[mai-gen-videob50](https://github.com/Nick-bit233/mai-gen-videob50)。
- 感谢 NiceGUI、FFmpeg、yt-dlp、bilibili-api-python 等开源生态，以及水鱼查分器、落雪查分器、CHUNITHM-NET、ChuniSupport 与社区谱面录制者。
- 本项目采用 **MIT License** 开源（详见 `LICENSE`）；游戏内曲绘与字体版权归原权利方所有。
