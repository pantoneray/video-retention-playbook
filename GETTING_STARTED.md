# 使用指南与实操示例（Getting Started）

本指南面向创作者与运营团队，说明如何在 **Windows / macOS / Linux** 下用好 `video-retention-playbook` 的 4 种工作模式。

> **核心理念**：不要拿 15 秒短视频的节奏硬套 5 分钟视频，也不要只看文字稿猜一条视频为什么爆。始终先让本地脚本提取客观时间轴证据，再结合方法论手册下判断。

---

## 一、环境检查与基础命令对照

| 动作 | Windows (PowerShell / CMD) | macOS / Linux (Bash / Zsh) |
| :--- | :--- | :--- |
| 一键建虚拟环境并装依赖 | `.\install.bat` 或 `.\install.ps1` | `./install.sh` |
| 检查 Python / 依赖版本 / FFmpeg | `.\check-env.ps1` | `./check-env` |
| 运行离线全链路自检 | `.\.venv\Scripts\python.exe tests\test_smoke.py` | `.venv/bin/python tests/test_smoke.py` |
| 安装到 Codex Skill 目录 | `.\.venv\Scripts\python.exe scripts\install_skill.py --agent codex` | `.venv/bin/python scripts/install_skill.py --agent codex` |
| 安装到 Claude Code 目录 | `.\.venv\Scripts\python.exe scripts\install_skill.py --agent claude` | `.venv/bin/python scripts/install_skill.py --agent claude` |
| 安装到通用 `.agents/skills` | `.\.venv\Scripts\python.exe scripts\install_skill.py --agent agents` | `.venv/bin/python scripts/install_skill.py --agent agents` |
| 安装到自定义路径 | `.\.venv\Scripts\python.exe scripts\install_skill.py --target "D:\MySkills\video-retention-playbook"` | `.venv/bin/python scripts/install_skill.py --target "/path/to/video-retention-playbook"` |

> **Windows 提示**：如果 `ffmpeg` 安装在自定义目录且未加入系统 `PATH`，可在任意命令传入 `--ffmpeg "C:\path\to\ffmpeg.exe"`，脚本会自动在同一目录寻找兄弟程序 `ffprobe.exe`；或设置环境变量 `FFMPEG_BIN` / `FFPROBE_BIN`。

---

## 二、四大场景实战用法（附可直接发给 AI 的指令）

### 场景 1｜拆对标（Outlier 筛选 + 爆款 vs 扑街控制变量解剖）

**适合时机**：刷到一个小号突然爆了，想搞清楚它到底赢在开场、结构、选题还是纯粹吃热点红利。

1. **筛选单频道 Outlier 异常值与同周期爆/扑对照**（支持 CSV、JSON、或 `yt-dlp --flat-playlist --dump-json` 导出的 JSONL）：
   ```bash
   # macOS / Linux（Windows 将 .venv/bin/python 替换为 .\.venv\Scripts\python.exe）
   .venv/bin/python scripts/outlier_scan.py channel_videos.csv --as-of 2026-12-21 --json-out out/outliers.json
   ```
2. **把爆款与同号扑街款做同屏时间轴抽帧解剖**：
   ```bash
   .venv/bin/python scripts/dissect_video.py viral.mp4 --compare flop.mp4 --srt viral.srt --compare-srt flop.srt --out-dir out/teardown
   ```
3. **直接发给 AI 的提示词**：
   ```text
   请启用 video-retention-playbook 的「模式 A（拆对标）」。
   我本地有对标频道的导出表 channel_videos.csv，以及爆款 viral.mp4 和同号低播款 flop.mp4。
   请先运行 outlier_scan.py 和 dissect_video.py 获取客观数据与同屏抽帧图，再按四步决策链输出：
   1) 时间码观测事实（首帧动态、起音延迟、切镜节奏、静音骤停）；
   2) 可迁移节奏机制 vs 不可迁移的外部干扰因素；
   3) 迁移到我下一条视频的具体改造动作；
   4) 改后复验指标。
   ```

---

### 场景 2｜诊废片（破解「高完播却低播放 / 划走率高 / 零评论」）

**适合时机**：成片制作精良、看进去的人完播率很高，但总播放卡在基础流量池，或继续观看率一路走低。

1. **先跑客观节奏听诊**：
   ```bash
   .venv/bin/python scripts/pacing_qc_gate.py my_video.mp4 --json-out out/qc.json
   ```
2. **直接发给 AI 的提示词**：
   ```text
   请启用 video-retention-playbook 的「模式 B（诊废片）」。
   原片路径：my_video.mp4（时长 2:10）。
   后台数据：播放 540，继续观看率从 71.8% 跌到 70.7%，平均观看百分比 APV 108%，0 评论。
   请先运行 pacing_qc_gate.py 与 dissect_video.py，对照四象限病因矩阵给我：
   1) 数据可信度分级与象限归属；
   2) 优先病因假设与替代解释；
   3) 精确到秒的最小手术方案（不动好段落，只改病灶）；
   4) 重剪后的复验门槛。
   ```

---

### 场景 3｜排节奏（把平铺直叙文稿重编为自适应时长节拍表）

**适合时机**：手里已有真实素材/口播稿，准备拍或剪成 25 秒、60 秒、120 秒或 5 分钟视频。

**直接发给 AI 的提示词**：
```text
请启用 video-retention-playbook 的「模式 C（排节奏）」。
目标时长约 110 秒（允许按内容密度微调），下面是我的原始文稿：[粘贴文稿]。
请先确定自适应时长分档，再按手册输出：
1) 核心内容承诺与分档理由；
2) 推荐结构（动态冷开场 + Re-Hook + Silence Drop 留白点 + 克制点题与开放追问）及一种可替代结构对比；
3) 可直接给剪辑/配音执行的导演节拍表（Markdown 表格 + beats.json）；
4) 成片渲染后的质检复验标准。
```

---

### 场景 4｜过闸门（成片出街前客观防呆体检）

**适合时机**：剪辑导出成片准备上传平台前，做最后一道机械防呆检查。

```bash
# 标准质检（自动识别时长分档）
.venv/bin/python scripts/pacing_qc_gate.py final.mp4 --srt final.srt --beats-json beats.json --json-out out/final_qc.json

# 若某个镜头是导演刻意设计的静默或固定机位开场，可显式登记豁免理由（原始测量值仍保留在 JSON 中）
.venv/bin/python scripts/pacing_qc_gate.py final.mp4 --waive "frame0_motion:intentional_direct_to_camera_opening" --json-out out/final_qc.json
```

**退出码说明**：
- `0`：无未豁免的 `FAIL` 项（加 `--strict-warn` 时 `WARN` 也会返回 `1`）；
- `1`：存在未豁免的节奏/声画硬缺陷（如第 0 帧疑似压入静态海报、起音过慢、字幕交叠）；
- `2`：输入参数非法、媒体文件损坏、无视频流或缺少 FFmpeg。

---

## 三、常见问题排查

1. **Windows 提示 `ffmpeg not found`**：运行 `winget install Gyan.FFmpeg` 后**关闭并重新打开**终端，再执行 `.\check-env.ps1`。
2. **Windows PowerShell 提示禁止运行脚本（ExecutionPolicy）**：直接双击或运行 `.\install.bat`（内部已封装 `-ExecutionPolicy Bypass`），或手动执行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\check-env.ps1`。
3. **路径包含中文或空格报错**：所有脚本内部均使用纯 FFmpeg 管道 + `Pillow` + 显式 UTF-8 编码，原生支持中文与空格路径；在命令行传参时请用双引号包裹路径（如 `"D:\视频拆解\样片 01.mp4"`）。
4. **如何确认所有隐私与安全边界**：请参阅 [PRIVACY.md](PRIVACY.md)。
