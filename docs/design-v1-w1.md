# v1 W1 设计补充（2026-10-21）

依据飞书《babycare 完整开发框架 v1.1》，用户 2026-10-21 批准落地开发（交互式，取代 D-20261021-PAUSE 的暂停状态；每日自动开发定时器保持禁用）。

## 1. 同事部署方式：标准 X5 系统 + 仓库 + `./install.sh`
- 前提：官方 RDK X5 系统镜像（RDK OS 3.5.x，Server 或 Desktop 均可），**不**制作自定义镜像，**不**用 Docker。
- 步骤：`git clone` 仓库 → `sudo ./install.sh`。脚本幂等，支持 `--dry-run` / `--uninstall` / `--enable-capture`。
- 脚本职责（见仓库根目录 `install.sh` + `models/manifest.json`）：
  1. 检查 aarch64；apt 安装 ffmpeg、python3-venv/numpy/scipy、libasound2 等。
  2. 同步代码到 `/opt/babycare/app`；创建 `/opt/babycare/venv`（`--system-site-packages`，pip 仅补 tflite-runtime）。
  3. 按 manifest 下载并 sha256 校验 YAMNet 与 go2rtc 官方 arm64 二进制 → `/opt/babycare/models`、`/opt/babycare/third_party/go2rtc/current`。
  4. 写入 `/etc/systemd/system/babycare-{go2rtc,audio,feedback}.service`；**默认只 enable feedback**，主采集（go2rtc+audio）默认不启用。
  5. 配置：`/etc/babycare/go2rtc.yaml`（若不存在）、`/etc/babycare/cry.json`（推荐默认：阈值 0.10，2/3 窗）、状态目录 `/var/lib/babycare`。
  6. 系统用户 `babycare`（audio/video 组）。**不**改 cam-service / babycare-portal / 录像盘 / babycare-daily.timer。
- 回滚：
  - 停主采集：`sudo systemctl disable --now babycare-go2rtc babycare-audio`
  - 全卸载（保留 `/etc/babycare` 与 `/var/lib/babycare` 与录像盘）：`sudo ./install.sh --uninstall`
- 验收：`sudo ./install.sh --dry-run`；正式装后访问 `http://<板IP>:8099/` 反馈页。

## 2. 问题收集（同事试用期）
- 数据层：`babycare/feedback.py`（events / event_clips / feedback + stats / list_recent / report_missed）。
- **本地反馈页**：`python3 -m babycare.feedback_ui`（systemd: `babycare-feedback`，默认 `:8099`）。
  - 最近事件旁「正确 / 误报 / 漏报」+ 备注；标记时 pin 片段。
  - 「报告漏报」表单（reviewer 事件）。
  - 误报率/召回统计；「导出诊断包」。
- 诊断包：`babycare/diag_bundle.py` → tar.gz：脱敏配置、journal 摘录、版本、自检、最近事件与已 pin 片段清单；**默认不含大录像**（勾选才附带 ≤64 MiB 的 pin 文件）。

## 3. 音频连续采集（W1 本段已实现）
- 绕开 编码→HLS→解码 链路：`babycare/audio/alsa.py` 以 ctypes 直接调用 libasound，`hw:CARD=PIXY` S16_LE 单声道 48 kHz，周期 20 ms、缓冲 0.5 s。
- 间隙检测 `continuity.GapTracker`：每次读取后用 `snd_pcm_htimestamp` 取 (avail, 硬件时间戳)，offset = tstamp − (已读+avail)/rate；**时钟跳变需连续两次读取都超容差才算间隙**（防瞬时时间戳毛刺），xrun 立即判定；慢漂移按 EMA 跟随。
- 环形缓冲 `ring.PcmRing`：按虚拟样本序号（含缺失样本）存储，跨间隙的窗口直接拒绝，不拼接、不补零。
- 哭声推理 `cry.YamnetCry`：YAMNet TFLite（CPU/XNNPACK，2 线程），48k→16k `resample_poly`，0.975 s 窗口；仅测量，不进告警链路。
- 实测见 docs/validation-audio-w1.md。

## 4. 视频采集：go2rtc 单源分发（W1 第二段）

- PIXY `/dev/video0` 只由 go2rtc 打开（原生 v4l2，MJPEG 1280x720@30 直通）。
  `deploy/go2rtc/go2rtc.yaml`：API/RTSP 仅监听 127.0.0.1，WebRTC 关闭。
- 检测取帧：`/api/frame.jpeg?src=pixy` 或长连 `/api/stream.mjpeg?src=pixy`。
- 录像视频：`pixy_h264` = exec ffmpeg 读 go2rtc 自己的 HTTP MJPEG → 720p15 H.264（GOP 2s）→ RTSP。
  不用 RTSP 取 MJPEG：实测 go2rtc 对 RTSP MJPEG 消费者占满约 1 核（RFC 2435 重打包），HTTP MJPEG 约 3%。
  不用 `ffmpeg:` 源：go2rtc 1.9.14 拒绝 Ubuntu 22.04 的 ffmpeg 4.4.2（unsupported version）。
- 录像音轨：`babycare.audio.server` 独占 PIXY ALSA，环形缓冲供检测，UNIX socket 输出原始 PCM 给录像；
  间隙在录像轨用静音补齐（计入 `filled_ms_recording`），检测窗口永不跨间隙。
- 与 cam-service 的关系：cam-service 是 hobot MIPI ISP/sensor 守护（只持有 `/dev/isc`，0% CPU，~4.6 MB），
  与 USB PIXY 无关 → **并存**，不替代、不停用。
- 录像 spooler（`babycare/capture/`）已实现：墙钟分段 + ALSA 锚定音频块 + ClipPlanner（预录 10 s / 后录 15 s / 最长 600 s）+ 看门狗。
  **固定视频链路延迟（clap calibration）尚未做** → 主采集暂未切换。见 docs/validation-gate-w1.md。
- 服务模板：`deploy/babycare-go2rtc.service.example`、`deploy/babycare-audio.service.example`、`deploy/babycare-feedback.service.example`。
  `install.sh` 默认只启用 feedback；go2rtc/audio 需 `--enable-capture`（等拍手校准后）。

## 5. 哭声判定（W1 离线评测后的推荐默认）
- 规则：`babycare/audio/cry_rule.CryRule`，只用 YAMNet「Baby cry, infant cry」分数。
- **默认**：阈值 **0.10**，最近 **3** 窗中 **2** 窗达标，不应期 30 s；音频间隙 `reset()`。
- 依据与风险见 docs/validation-cry-w1.md（用户 2026-10-21 确认采用）。

## 6. 当前落地状态（2026-10-21）
| 项 | 状态 |
|---|---|
| 音频连续采集 + 间隙确认 | 已实现并 soak |
| go2rtc 单源 + 音频 socket | 已实现；与 cam-service **并存** |
| 录像 spooler / 门控 / intervals | 已实现；**等拍手校准后才切主采集** |
| 哭声多窗规则 | 推荐默认已写入；用户已确认 |
| install.sh + 反馈页 + 诊断包 | 本段交付 |
| 飞书文档 | **不在此仓库更新**（由维护者另行处理） |

## 2026-10-22 拍手校准（Option A）

- 算法：手部 ROI 合手停顿配对；过滤无手部匹配的 onset（办公室杂音可容忍）。
- 写入 `/etc/babycare/av.json`：`video_latency_s = 0.158`（第2次录像，5 clap，残余中位 0 / MAD 17 ms；受 15 fps ≈67 ms 帧间隔限制）。
- **主采集仍未启用**；切换前须替换板上旧 preview `go2rtc.yaml`、放开权限、补齐 `pixy`/`pixy_h264`、安装 gate 单元等（见 `docs/validation-capture-w1.md`）。

## 2026-10-22 主采集切换

- 已启用：`babycare-go2rtc` + `babycare-audio` + `babycare-gate`（`video_latency_s=0.158`）。
- cam-service / portal / feedback 保留；录像盘未改。
- 回滚：`sudo systemctl disable --now babycare-gate babycare-go2rtc babycare-audio`。

## W1 gate 片段存储

- 路径：`/mnt/babycare-data/babycare/gate-clips/`（录像盘；含 clips、snapshots、intervals sqlite）。
- 本地 `/var/lib/babycare/gate/` 仅保留启用初期浸泡残留（见目录内 MOVED.txt）。

## 2026-10-23 在线哭声

- gate 并行：视觉 YOLO 门控 + YAMNet CryMonitor（cry.json 可关）。
- 飞书框架文档已升 v1.3（双线图 + §12 睡醒/动作草案）。
