# W1 采集验证：go2rtc + 音频服务 vs 旧单 ffmpeg 管线（2026-10-21，X5 公司板）

条件：PIXY MJPEG 1280x720@30 输入，录像 720p15 libx264 ultrafast + AAC 64k；cam-service、portal 全程 active。
go2rtc v1.9.14 官方 `go2rtc_linux_arm64`，sha256 359fabad…904b50（与 GitHub release digest 一致）。

| 指标 | 旧：单 ffmpeg v4l2+ALSA→HLS | 新：go2rtc + audio.server + 录像 ffmpeg |
|---|---|---|
| 70 s 录像视频帧 | 1050（15.0 fps） | 1056（15.1 fps） |
| 音频时长/间隙 | 70.03 s；间隙不可观测 | 70.00 s；gap 0、xrun 0、max jitter 0.85 ms、补静音 0 |
| CPU（单核%，稳态 60 s） | 120 | 134（含 2 Hz 取帧；转码 ffmpeg ~110） |
| 内存 RSS 峰值 | 100 MB | 166 MB（音频 21 / go2rtc+转码 88 / 录像 57） |
| 检测取帧 | 不支持（设备被独占） | frame.jpeg 平均 55 ms、最大 216 ms，113/113 成功 |
| 音频供 YAMNet | 不支持（ALSA 独占） | 环形缓冲直接供给 |
| 音视频同步 | 单进程设备时间戳，起点差 21 ms | **未达标**：两路各自从 0 计时，视频首包 2.7 s，起点偏差可达秒级（待 spooler） |
| 预录 | HLS RAM spool 天然支持 | **未实现**（go2rtc 不缓存；待 spooler） |
| 崩溃自恢复（systemd Restart=always, 1 s） | 由 live_archive 监督重启 | kill -9 go2rtc → 2.2–2.4 s 出帧；kill -9 音频 → 1.6–2.4 s 出 PCM |

其他：RTSP 取 MJPEG 会让 go2rtc 占满 ~1 核，已改为 HTTP MJPEG（~3%）。go2rtc 停止消费后 CPU 回到 0。
结论：并存 cam-service（与 PIXY 无关）；go2rtc 管线在取帧、音频连续性、共享上更优，CPU/内存略高；
同步与预录须在 (2) spooler 完成后才切为主采集。

## 拍手 A/V 校准 第 1 次（2026-10-22 21:02，公司板）—— 结果不可信，需重拍

- 录制：`/opt/babycare/dev/clap-20261022-210213/ev01-p01.mp4`（139.3 s，69 段 2 s TS，0 视频断续；末尾 136–138 s 处 5 个音频小间隙共 95 ms）。链路 = go2rtc + 音频服务 + 录像缓冲，`video_latency_s=0`。
- `clap.py`（±1 s）：检出 54 个“拍手”，偏差中位 +0.079 s，**极差 1.98 s，MAD 0.475 s，仅 16.7% 落在中位 ±1.5 帧内**。±3 s / ±4 s 窗口下中位分别为 +0.015 / −0.378 s，极差 5.9 / 7.9 s，即结果随搜索窗口漂移。
- 全片 / 分时段（8–45、25–45、55–95、100–140 s）的音频起音强度与视频运动互相关：相关系数 ≤0.15，各时段最佳滞后互不一致（−2.6、+2.39、−1.53 s ……），没有共同峰值。
- 原因（看缩略图与起音序列）：连续快速拍手（约 1–2 s 一下）且夹杂说话/敲击，音频起音 54 个；摄像头仰拍，手部只占画面小块，整帧差分能量弱（中位 0.58，p99 16）。若真实滞后达秒级，±1 s 内配对必然混叠。
- 结论：**不写入配置，不切换主采集。** 需重拍。
- 另见：21:04:34 起内核 `retire_capture_urb` 告警，21:04:49 PIXY USB 断开并重新枚举（在片段结束 21:04:38 之后），视频节点由 `/dev/video0` 变为 `/dev/video1`；`deploy/go2rtc/go2rtc.yaml` 与 `/etc/babycare` 里写死 `/dev/video0` 的配置在此状态下会打不开设备。

重拍要求：镜头齐胸、双手完整入画；安静（不说话、不打字）；单次响亮拍手 8–10 下，**每下间隔 ≥6 s**（让 ±3 s 搜索窗不混叠），拍完双手静止。分析用 `python3 -m babycare.capture.clap clip.mp4 --window 3`，只有 `credible: true`（≥3 次、≥60% 在中位 ±1.5 帧内、MAD ≤1 帧）才写入 `video_latency_s`。

### 重拍准备（2026-10-22 21:15）
- PIXY 设备改用稳定路径 `/dev/v4l/by-id/usb-EMEET_EMEET_PIXY_<serial>-video-index0`：`deploy/go2rtc/go2rtc.yaml` 改为占位符 `@PIXY_VIDEO@`，由 `deploy/pixy-device.sh render` 渲染；`install.sh` 首次写 `/etc/babycare/go2rtc.yaml` 时自动探测，已有文件仍保留但若写死 `/dev/videoN` 会告警；诊断包 self-check 增加 `pixy_by_id`。
- 公司板：`/etc/babycare/go2rtc.yaml` 仅 `usb_pixy` 的 `-i /dev/video0` 改为 by-id 路径（备份 `/etc/babycare/go2rtc.yaml.bak-20261022`）。该文件只被已停用的 `babycare-go2rtc` / `babycare-preview` 引用，portal 不读。
- 自检：21:04:49 之后无新的断开；ffmpeg 直读 by-id 3 s 得 90 帧 @30 fps；go2rtc 经 by-id 出帧正常，退出后设备释放。
- 新脚本 `experiments/clap_session.sh`：150 s 窗口、启动打印拍手要求（写入 INSTRUCTIONS.txt）、设备缺失/占用即中止、结束后 `clap --window 3` 写 clap.json，并记录录制期间 USB 事件。

## 拍手 A/V 校准 第 2 次（2026-10-22 21:23，公司板）—— 工具判定不可信，未写配置

- 录制：`/opt/babycare/dev/clap-20261022-212305/ev01-p01.mp4`，168.0 s，84 段，0 视频断续，**0 音频间隙**，spooler 0 重启；录制期间 0 次 USB 断开/告警（by-id 路径 → /dev/video1）。
- `clap.py --window 3`：13 个起音配对，中位 +0.023 s，极差 4.79 s，MAD 0.361 s，inlier 23.1%，`credible: false`。
- 原因：真正在画面内的拍手只在约 42–82 s（7 个起音，其中 42.95/44.74 间隔仅 1.8 s，像试拍）；12.5 s 为拿手机，约 84 s 后人转去敲键盘，105–112 s、163 s 的起音为键盘/杂声，与无关运动配对。另外“最大运动帧”会在“分手”与“合手”两个运动峰之间跳，单靠最大值不稳。
- 人工核查 5 个干净拍手（49.63/55.77/64.03/73.07/81.59 s，手部 ROI 帧差）：每个都呈“分手峰 → 合手峰 → 骤停”，合手峰都落在起音后第 0–1 帧，骤停（接触）在起音后 1–2 帧。按“最后一个高运动帧与静止帧之间”为接触时刻估计：+0.056 / +0.123 / +0.124 / +0.102 / +0.106 s，中位 **≈ +0.106 s（画面晚于声音）**，极差 0.068 s（≈1 帧 @15 fps），MAD ≈0.017 s。该估计为分析中途改方法所得，未经 `clap.py` 自动复现，故**不写入 video_latency_s**。
- 注意：录像流为 15 fps，帧间隔 67 ms，与 <67 ms 目标同量级；按帧计量的残余验证分辨率有限。

## 拍手算法改进 + 复算（2026-10-22 21:36，Option A）

### 算法
- 音频起音仍用包络；配对改为**手部 ROI**（160×90 帧的胸前区域）上的「合手峰 → 骤停」接触时刻，而非整帧最大运动。
- 接触搜索固定在起音附近约 ±0.4 s（与 `--window` 解耦），避免第二次「分手」峰被当成接触。
- 无手部停顿匹配的 onset 丢弃（`dropped`，原因 `no_hand_stop`），以容忍办公室人声/键盘。
- `credible`：≥3 次、≥60% 在中位 ±1.5 帧内、MAD ≤1 帧。

### 复算结果
| 片段 | claps | median | MAD | inlier | spread | credible | dropped |
|---|---|---|---|---|---|---|---|
| 21:02 第1次 | 7 | +0.221 s | 0.023 | 71.4% | 0.483 | true* | 47 |
| 21:23 第2次 | 5 | **+0.158 s** | 0.017 | 100% | 0.086 | **true** | 8 |

\*第1次虽过门槛，但含试拍/杂段且中位与第2次差约一帧；**以更干净的第2次为准写入配置**。

### 写入
- `/etc/babycare/av.json`：`video_latency_s: 0.158`（新建；`install-flags.json` 备份为 `.bak-20261022` 并标记校准完成）。
- 仓库：`configs/av.example.json`；`spooler`/`gate` 默认从该文件读延迟。

### 残余（同第2次片段，`--residual 0.158`）
- 中位 **0.000 s**，MAD 0.017 s，极差 0.086 s，5/5 inlier。
- 单次残余 ∈ [−0.017, +0.069] s。**15 fps 录像流帧间隔约 67 ms，残余目标与一帧同量级；无法分辨更细的亚帧偏差。**

### 主采集仍未启用
见本节后「切换前阻塞项」。

### 切换主采集前仍须处理（未做）
1. `/etc/babycare/go2rtc.yaml` 仍是旧 preview 配置（`usb_pixy`/`ipc_*`），**没有**仓库模板里的 `pixy` / `pixy_h264` 流；且文件权限 `0600 root:root`，`babycare` 用户跑的 `babycare-go2rtc` 读不到。需用 `deploy/pixy-device.sh render` 生成新配置并 `0644`/`root:babycare`，保留 `.bak-20261022`。
2. `install.sh` 未安装 **gate** systemd 单元（只有 go2rtc/audio/feedback）；主采集链路缺门控服务定义。
3. `babycare-audio` / `babycare-go2rtc` 仍 disabled；启用前确认 PIXY by-id 路径、av.json 已读到、cam-service/portal 不受影响。
4. 录像流为 15 fps H.264：A/V 残余验证分辨率 ≈67 ms；若产品要更紧的同步，需提高录像帧率或改用更高帧率源做校准。
5. 旧 `/etc/babycare/capture*.json` 仍指向 `/dev/video0`（旧管线）；与主采集切换无关但易误导。

## 主采集启用（2026-10-22 21:43，公司板）

### 变更
- `/etc/babycare/go2rtc.yaml`：用 `deploy/pixy-device.sh render` 写入 `pixy`/`pixy_h264`（by-id）；`0640 root:babycare`；备份 `go2rtc.yaml.bak-20261022`（原 preview）与 `go2rtc.yaml.bak-20261022-pre-enable`。
- 新增 `deploy/babycare-gate.service.example`；`install.sh` 安装/启用 go2rtc+audio+gate；gate `--seconds 0` 常驻；读 `/etc/babycare/av.json` 延迟。
- PIXY 声卡节点属组 `misc`：服务 `SupplementaryGroups=audio misc`；`usermod -aG misc babycare`；`deploy/99-babycare-pixy.rules`。
- 同步最新 `babycare/` 到 `/opt/babycare/app`。

### 启用结果
- `babycare-go2rtc` / `babycare-audio` / `babycare-gate`：**enabled + active**；feedback/cam-service/portal 仍 active。
- 录像盘 `/mnt/babycare-data` 占用未变（未写入）。

### 浸泡 ~3 min（21:44–21:47）
| 项 | 结果 |
|---|---|
| 音频 | 176 s，**0 gaps**，0 xruns，usable_window_ratio=1.0；max_jitter 0.87 ms |
| 视频 | go2rtc 出帧；spooler ≥22 个 2 s TS 段持续增长 |
| 门控 | intervals EMPTY≈120 s / STILL≈54 s / ACTIVE 12.7 s；snapshots 有 |
| 录像 | 自然活动触发 clip `act-1792676783-001-p01.mp4`（40 s，`video_latency_s: 0.158`，mux_rc=0） |
| 崩溃恢复 | `kill -9` go2rtc → 自动重启且可取帧；`kill -9` audio → 自动重启，0 gaps |
| CPU | go2rtc ~4%、audio ~2%、gate ~16%（含 BPU） |

### 回滚
```
sudo systemctl disable --now babycare-gate babycare-go2rtc babycare-audio
# 可选恢复旧 preview 配置:
# sudo cp -a /etc/babycare/go2rtc.yaml.bak-20261022 /etc/babycare/go2rtc.yaml
```
板上说明：`/opt/babycare/ROLLBACK-CAPTURE.txt`。

## W1 gate 片段改存录像盘（2026-10-22 22:15）

- **新路径**：`/mnt/babycare-data/babycare/gate-clips/`（其下 `clips/`、`snapshots/`、`babycare.sqlite`）。
- 父目录 `/mnt/babycare-data/babycare` 保持不可列目录，仅加 **o+x（701）** 以便 `babycare` 用户按已知路径写入，不暴露 `continuous/` 等既有录像。
- 旧本地浸泡输出保留在 `/var/lib/babycare/gate/`（含 `MOVED.txt`），未删除。
- `deploy/babycare-gate.service.example`：`--out` 指向上述路径；`RequiresMountsFor=/mnt/babycare-data`；`ExecStartPre=+` 以 root 建目录/改属主。

### 验证
- 短暂停 gate，用 spooler 写验证片段 `ev01-p01.mp4`（22.0 s，0 音视频间隙，`video_latency_s=0.158`）到新 `clips/`。
- 录像盘 Used 增加 **7 827 456 B**（≈ clip 7 821 857 B + 元数据）；未动其他目录。
- 音频连续：duration 持续增长、0 gaps；go2rtc 可取帧；随后 gate 已重启且 active；cam-service/portal/feedback 未动。

### 回滚路径
见 `/opt/babycare/ROLLBACK-CAPTURE.txt`：把 unit 的 `--out` 改回 `/var/lib/babycare/gate` 后 `daemon-reload && restart babycare-gate`。

## 长浸泡基线（2026-10-22 23:42 北京时间）

主采集保持运行（go2rtc/audio/gate/feedback enabled+active）。状态导出：

```
ssh babycare-company /opt/babycare/dev/soak_status.sh
ssh babycare-company /opt/babycare/dev/soak_status.sh --json
```

源：`experiments/soak_status.sh`。基线 JSON：`/root/.local/state/w1-soak-20261022/baseline-20261022T2342.json`。

| 项 | 值 |
|---|---|
| go2rtc 进入 | 21:47:00（NRestarts=1，来自启用时 kill 测） |
| audio 进入 | 21:47:06（NRestarts=1）；连续 **6934 s，0 gaps，0 xruns** |
| gate 进入 | 22:15:59（路径迁到录像盘后；NRestarts=0） |
| gate-clips | 13 mp4 / 47 jpg；intervals ACTIVE 13×257s / EMPTY 11×3404s / STILL 16×1215s（1 open STILL） |
| disk used | 165260673024 B @ `/mnt/babycare-data` |
| PIXY | by-id → `/dev/video1`，存在 |
| latency | 0.158 s |
