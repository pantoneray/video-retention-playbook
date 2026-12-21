# Video Retention Playbook

一套**跨视觉媒介通用、全时长自适应**的视频逆向拆解、留存病因会诊与注意力节奏重构方法论 AI Skill，配套零付费 API 的本地跨平台听诊脚本（完整兼容 **Windows 10/11、macOS 与 Linux**）。

它不是绑定某款剪辑软件或动画画风的模板，而是将创作者与 AI Agent（Codex / Claude Code / Antigravity）的分析过程标准化为 **4 个可复算闭环**：

| 模式 | 解决什么问题 | 核心产出 | 配套本地脚本 |
| :--- | :--- | :--- | :--- |
| **模式 A｜拆对标** | 避免凭感觉抄爆款，区分“可迁移节奏机制”与“不可迁移流量红利” | 单频道 Outlier 榜单、同周期爆/扑对照组、声画词三轨时间轴解剖报告 | `scripts/outlier_scan.py`<br>`scripts/dissect_video.py` |
| **模式 B｜诊废片** | 拆穿「APV（平均观看百分比）>100% 却卡在几百播放」「划走率下滑」「零评论」的真实病因 | 双主轴四象限诊断结论、替代解释、最小秒级手术单与复验目标 | `scripts/dissect_video.py`<br>`scripts/pacing_qc_gate.py` |
| **模式 C｜排节奏** | 按视频真实时长动态匹配波峰结构，拒绝一刀切硬套模板 | 跨媒介通用导演节拍表（Markdown + `beats.json`）与声场/切镜锚点 | `references/03-adaptive-pacing-architecture.md`<br>`references/04-beat-sheet-template.md` |
| **模式 D｜过闸门** | 发布前客观拦截片头静态海报、起音延迟、单镜呆滞、字幕交叠与响度异常 | 四态（`PASS/WARN/FAIL/N/A`）量化体检 JSON，支持导演人工豁免记录 | `scripts/pacing_qc_gate.py` |

---

## 一、快速安装（macOS / Linux / Windows 全兼容）

### 方式 1：复制下面这段话发给你的 AI 助手（Codex / Claude Code / Antigravity）

```text
请帮我安装并使用 video-retention-playbook 方法论 Skill：
https://github.com/pantoneray/video-retention-playbook

请先阅读仓库里的 README.md、GETTING_STARTED.md 和 SKILL.md。
从 v1.0.0 Release 下载 video-retention-playbook-1.0.0.zip 与 .sha256 文件，核对 SHA256 后解压安装：
- Windows 用户运行 install.bat（或 powershell -ExecutionPolicy Bypass -File .\install.ps1），再用 .\check-env.ps1 检查环境；
- macOS / Linux 用户运行 ./install.sh，再用 ./check-env 检查环境；
- 如需安装到 AI Agent 的 skills 目录，请运行 python scripts/install_skill.py --agent <codex|claude|agents>（自定义目录请用 --target <目录路径>）。

安装完成后，运行离线自检 tests/test_smoke.py 确认所有脚本与 FFmpeg 就绪，并告诉我如何开始第一次“拆对标”或“诊废片”。
```

### 方式 2：手动安装（3 分钟完成）

#### 1. 环境前提
- **Python 3.9+**（推荐 3.10–3.12）
- **FFmpeg & FFprobe**：
  - **Windows**：在 PowerShell 运行 `winget install Gyan.FFmpeg`（或 `choco install ffmpeg` / `scoop install ffmpeg`），安装后重开终端；
  - **macOS**：`brew install ffmpeg`；
  - **Linux (Ubuntu/Debian)**：`sudo apt-get install -y ffmpeg`。

#### 2. 从 Release 下载并校验（推荐）
前往 [Releases 页面](https://github.com/pantoneray/video-retention-playbook/releases/tag/v1.0.0) 下载 `video-retention-playbook-1.0.0.zip` 与 `video-retention-playbook-1.0.0.zip.sha256`：

- **Windows (PowerShell)**：
  ```powershell
  Get-FileHash .\video-retention-playbook-1.0.0.zip -Algorithm SHA256
  Expand-Archive .\video-retention-playbook-1.0.0.zip -DestinationPath .
  cd .\video-retention-playbook
  .\install.bat
  .\check-env.ps1
  .\.venv\Scripts\python.exe tests\test_smoke.py --context release
  ```
- **macOS / Linux (Terminal)**：
  ```bash
  shasum -a 256 -c video-retention-playbook-1.0.0.zip.sha256
  unzip -q video-retention-playbook-1.0.0.zip
  cd video-retention-playbook
  ./install.sh
  ./check-env
  .venv/bin/python tests/test_smoke.py --context release
  ```

#### 3. 安装为 AI Agent 的 Skill（可选，支持 Codex / Claude Code / Antigravity）
- **Windows**：
  ```powershell
  .\.venv\Scripts\python.exe scripts\install_skill.py --agent codex
  # 或 --agent claude / --agent agents / --target "D:\MySkills\video-retention-playbook"
  ```
- **macOS / Linux**：
  ```bash
  .venv/bin/python scripts/install_skill.py --agent agents
  # 或 --agent codex / --agent claude / --target "/path/to/video-retention-playbook"
  ```
*(默认安全复制且遇冲突立即停止保护已有文件；需覆盖升级时加 `--force`，替换期间会自动建临时备份并在切换失败时自动回滚，切换成功后清理临时备份。)*

---

## 二、核心目录结构

- [SKILL.md](SKILL.md)：`< 4 KB` 瘦核心指令（仅保留不可替代的分析/导演判断与四模式路由）
- [GETTING_STARTED.md](GETTING_STARTED.md)：四大场景分步指南、可直接复制的 AI 提示词与排障说明
- [PRIVACY.md](PRIVACY.md)：公开分发脱敏边界说明
- `references/`（按需加载的方法论手册）：
  - [01-outlier-and-ab-teardown.md](references/01-outlier-and-ab-teardown.md)：单频道 Outlier 中位数法、同周期爆/扑控制变量拆解与声画词三轨剖析
  - [02-retention-clinic-matrix.md](references/02-retention-clinic-matrix.md)：双主轴四象限留存病因会诊矩阵与无后台数据降级预检法
  - [03-adaptive-pacing-architecture.md](references/03-adaptive-pacing-architecture.md)：四档无重叠自适应时长节奏模型（`<35s` / `35s<=D<75s` / `75s<=D<=180s` / `>180s`）、冷开场、J-Cut 与 `Silence Drop` 声景律动
  - [04-beat-sheet-template.md](references/04-beat-sheet-template.md)：跨媒介导演节拍表规范（Markdown + `beats.json`）与脱敏重建闭环案例
- `scripts/`：零付费 API 跨平台本地 CLI 工具（仅依赖 `numpy` 与 `Pillow`）
- `tests/test_smoke.py`：100% 离线跨平台端到端冒烟测试套件

---

## 三、开源协议

本项目基于 [MIT License](LICENSE) 开源，欢迎在团队内部分享、二次改造与扩展。
