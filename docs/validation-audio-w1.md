# W1 音频连续性实测（X5 实机，2026-10-21）

环境：RDK X5（RDK OS 3.5.0，桌面会话在线，Grok Bot 运行中），EMEET PIXY USB（`hw:CARD=PIXY`，S16_LE / 单声道 / 48 kHz，设备只支持该格式）。
代码：分支 dev/v1-w1 提交 a4c2de2；部署到 `/opt/babycare/dev/w1`（隔离目录，不触碰 current/releases）。
PulseAudio：sunrise 会话中 PIXY 卡 profile 由 `input:mono-fallback` 改为 `off`（用户级，module-card-restore 持久化），采集服务独占 `hw` 设备。
恢复：`sudo -u sunrise XDG_RUNTIME_DIR=/run/user/1000 pactl set-card-profile alsa_card.usb-EMEET_EMEET_PIXY_A260306000504765-02 input:mono-fallback`。

| 测试 | 结果 |
|---|---|
| 单元测试（tests/test_audio_continuity.py，12 项） | PC 与 X5 均通过 |
| 1 分钟冒烟（含 YAMNet） | 0 间隙，6/6 个 10 s 窗口可用，推理 p50 31 ms |
| 故障注入：SIGSTOP 0.3 s（小于 0.5 s 缓冲） | 0 间隙（缓冲吸收） |
| 故障注入：SIGSTOP 1.2 s | 检出 1 次 xrun 间隙 1223.7 ms，2/3 窗口可用 — 检测与定量有效 |
| **35 分钟连续采集 + 同时 1080p30 MJPEG 视频采集（ffmpeg v4l2 → null）+ 每秒 YAMNet** | 见下 |

35 分钟结果（`/opt/babycare/dev/soak-35min.json`）：
- 时长 2100 s，交付 100,787,520 样本；**间隙 0 次，最大间隙 0 ms，xrun 0**；时间戳回退 0（全部使用硬件时间戳）。
- 10 s 窗口 209/209 可用（100%）。
- 时间戳抖动最大 17.55 ms（低于 20 ms 容限，但余量小，见风险）。
- YAMNet（TFLite 2 线程 XNNPACK，CPU）：2098 次推理，0 次因间隙拒绝；延迟 p50 35.7 ms / p95 38.7 ms / max 130.2 ms（含 48k→16k 重采样）。
- CPU：采集+推理进程平均 6.97% 单核；整机 top 平均空闲 82%（含桌面、Grok Bot、视频采集）。
- 视频采集全程运行（video-ran-full）；cam-service、babycare-portal 全程 active，未停任何既有服务。
- 现场为办公环境：top 标签 Speech 1544 次，哭声最高分 0.0156（无婴儿哭声，未验证哭声检出率）。

风险与后续：
1. 抖动 17.5 ms 接近 20 ms 容限：计划改为"跳变需在下一次读取仍成立才判定间隙"（xrun 仍立即判定），消除瞬时抖动误判。
2. 哭声检出率需用公开哭声片段回放 + 现场播放验证（W1 第二段/W2）。
3. 录像需要音轨时，由采集服务从环形缓冲提供 PCM（PIXY 采集端只能有一个打开者），不再由 ffmpeg 直接打开声卡。
