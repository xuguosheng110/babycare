# W1 (2)：录像 spooler + 多帧门控验证（2026-10-21，X5 公司板）

> 2026-10-21 晚：用户确认哭声默认参数；拍手校准延后到到公司后再做。主采集仍未切换。

## 录像 spooler（`babycare/capture/`）
- 视频：常驻 ffmpeg 读 go2rtc `pixy_h264`（copy），墙钟包时间戳，2 s MPEG-TS 分段写 tmpfs，CSV 给出每段 epoch 起止。
- 音频：`babycare.audio.server --spool-dir` 写 ~1 s PCM 块，每块用 ALSA 硬件时间戳锚定到 epoch（实测 PIXY 时钟相对系统约 -97 ppm，逐块锚定不累积）。
- 剪辑：ClipPlanner 窗口 = [事件开始−10 s, 事件结束+15 s]，最长 600 s，超长按首尾相接分段（p01、p02…）；后录期内新事件并入同一剪辑。
  打开的剪辑把重叠的分段/音频块硬链接到工作目录，tmpfs 保留期（40 s）不会抢删。完成后视频 concat（copy），音频按视频捕获时间区间精确拼接，复用为 MP4 + JSON 元数据（实际区间、预录、视频断档、音频缺口、看门狗重启次数）。
- 看门狗：分段器 8 s 无新段或进程退出即重启，断档写入元数据。

| 实测（调度事件，max 45 s 用于测试分段） | 结果 |
|---|---|
| 预录实际 | 11.14–11.19 s（2 s 段粒度，≥10 s） |
| 后录/上限/分段 | 符合；merged 事件 ev02+ev03、ev04+ev05；超长切成 p01/p02/p03，首尾相接 |
| 剪辑内音视频时长 | 每个剪辑 video 与 audio 时长差 < 1 ms |
| 音频缺口 | 修复尾块等待后 0（修复前尾部 0.6–1.8 s） |
| kill -9 go2rtc（事件进行中） | 视频断档 5.0–5.1 s 并记录，音频不断，剪辑正常产出 |
| 音频连续性（全程） | gap 0、xrun 0 |
| 固定 A/V 偏差（视频链路延迟） | **未校准**：需现场拍手（`babycare/capture/clap.py`，`/opt/babycare/dev/clap-session.sh`） |

## 多帧门控（`babycare/gate/`）
- 状态：EMPTY / STILL / ACTIVE。3 fps 取帧（go2rtc frame.jpeg），YOLO26M BPU（已验证资产，hash 校验）person 框 + 框内（无人时全帧）帧差运动分数。
- 默认：窗口 3 s；在场比例 ≥0.5 为在场、≤0.1 为不在场；进入在场需持续 2 s；离开到 EMPTY 需不在场 30 s；运动 ≥0.02 为活动、≤0.008 为平静；进入 ACTIVE 需 1 s；离开 ACTIVE 需平静 10 s 且 ACTIVE 至少 5 s；不健康帧不计入，健康帧 <3 时保持原状态（unknown 不当 EMPTY）。
- 快照：EMPTY 每 600 s，STILL 每 60 s；ACTIVE 触发录像事件（事件开始取确认前 1 s）。
- `intervals` 表（与 feedback 同一 SQLite）：state、start/end、duration、ACTIVE 的 event_id；`snapshots` 表。

| 实测 | 结果 |
|---|---|
| BPU 推理 | p50 61–64 ms，p95 68 ms |
| 实时 240 s（夜间空办公室） | 720 帧/3 fps，取帧失败 0；EMPTY 240 s、快照 1；剪辑 0 |
| 全栈 CPU/内存（go2rtc+转码+分段+音频+门控） | 约 140% 单核，RSS 258 MB |
| 只读回放 A：10/16 16:06 起 20 段（20 min） | 13× 实时；在场 99%；ACTIVE 1176 s / STILL 22 s，3 个事件 |
| 只读回放 B：10/16 傍晚 40 段（39.6 min） | 在场 99.9%（最长无人 0.3 s，未覆盖离场）；ACTIVE 1562 s / STILL 810 s；22 个 ACTIVE 区间 → 合并后 6 个剪辑 1895 s |
| 源文件 | 回放前后 sha256 一致（录像盘 noatime，只读） |

局限：回放是办公室成人场景，无宝宝/无真值，只验证机制与稳定性，不验证阈值语义；EMPTY 转换仅单测与夜间实时覆盖。成人办公时运动分数 p50 0.019，接近 active_on，阈值需宝宝场景数据再定。

## 睡醒 FSM + 动作事件（2026-10-23）

- `babycare/gate/sleep_fsm.py`：STILL+无哭 ≥120s → ASLEEP；ACTIVE/哭 ≥30s → AWAKE；ASLEEP sticky；`/etc/babycare/sleep.json`；状态 `/run/babycare/sleep-status.json`；表 `sleep_intervals`。
- `babycare/gate/action_events.py`：`leaving`（STILL/ACTIVE→EMPTY，整帧有人→无人，无几何 ROI）；`still_too_long`（STILL≥1800s）；`/etc/babycare/action.json`；`/run/babycare/action-status.json`；表 `action_events`。
- 公司板：仅重启 gate；audio **0 gaps**；cry 保持 enabled。部署后 sleep=UNCERTAIN（当时 gate=EMPTY，符合启发式）；单测 11 passed（含 sleep sticky / cry wake / leaving / still_too_long）。
- 缺口：pose 遮挡、YOLOE、精确 ROI。
