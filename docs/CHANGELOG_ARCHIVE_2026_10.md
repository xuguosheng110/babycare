# Changelog

## 2026-10-30 algorithm v2 P1: de-false-positive perception

- New babycare/gate/perception.py: IoU tracks + static-background memory, yolov8s-pose head+shoulder verification (X5 BPU, babycare/gate/pose.py), low-light denoise with noise-adaptive motion threshold (triggers by luma or measured noise floor).
- Gate: stuck-ACTIVE fallback (ACTIVE >= 20 min with trusted boxes not moving -> STILL, logged, latched).
- All parameters in /etc/babycare/perception.json (configs/perception.example.json); missing file = v1 behaviour. install.sh downloads the pinned pose model + rdk_model_zoo runtime files.
- Offline eval babycare/gate/eval_p1.py (v1 vs P1 on the same frames).

## 2026-10-16 recording calendar and pre-encode replay clock probe

- Add Shanghai-time recording calendar, daily/hourly coverage and estimated storage, filtered pagination and stale-response protection; retain read-only finalized-media boundaries.
- Observe normalized archived PCM before AAC and compare with post-mux sample-clock statistics using bounded, strict metadata collection. Fail unknown; preserve originals and private derivatives on the bound disk.
- Distinguish replay observation from unavailable original ALSA timestamps; keep the 1ms gate, production capture and inference unchanged. Record two actual USB disconnect/recovery events separately from systemd restart counts.

## 2026-10-14 18:00 audio clock audit

- Compare encoded packet duration/DTS with native decoded sample clocks using exact arithmetic and unique position/PTS pairing; exclude trimming boundaries and keep ambiguous observations unknown.
- Validate two real finalized USB segments: discrepancies are observable in the encoded timeline, while hardware/ALSA/muxing cause remains unresolved. Keep capture, inference and window tolerance unchanged.

## 2026-10-14 LAN review milestone

- Add a read-only LAN portal for live capture metadata, explicit acceptance/algorithm status, finalized MP4 playback with Range support, and versioned documentation.
- Limit access to configured LAN peers/Host; reject unfinished media, path escapes and writes. Deploy separately from capture with bounded resources.

## 2026-10-14

- Gate audio window metadata on sample-clock continuity; discard pending eligibility across gaps, overlaps, rewind and invalid frames. Integrate with bounded replay probe without padding samples, invoking models or changing the recorder.
- Validate old/new real USB segments and native 48kHz decoding; window availability remains blocked by timestamp discontinuities.

## 2026-10-12

- Add a bounded finalized-segment parallel input probe with independent audio/visual decoders, per-track timeout/unknown and source mutation checks. Decode success is separate from timing continuity; replay never claims live freshness or semantic inference.
- Record real USB 3/5fps replay and millisecond-scale decoded audio discontinuities; no live capture release or retention change.

## 2026-10-10 18:00

- Add read-only per-track packet timing diagnostics to the decode audit; configured USB audio is required. Detect invalid/nonincreasing times, presentation gaps/overlaps and A/V endpoint offsets while tolerating B-frame reordering and AAC priming.
- Record user-confirmed physical tracking, first daily scheduled delivery, and three bounded real USB samples. Physical A/V sync, live algorithm fan-out and 72-hour acceptance remain pending.

- 2026-10-09 19时：纯PTS审计工具两板各12项检查通过；真实IPC四轮480帧元数据发现启动重复/倒退，copyts未消除。保留全段拒绝和尾段诊断，未将管道接收时刻当采集时钟，未启用推理或改录像。详见validation-pts-audit.md。

- 2026-10-09 17时：Claude Code实现容量1最新帧实验队列并修复大整数PTS重放漏洞；Codex两板各68项相关检查与20Hz输入/3、5Hz消费合成短测通过。过期帧不交付，丢帧不桥接在场/离开证据；真实相机时钟、推理与周期检查仍未接入，采集未改动。详见validation-frame-queue.md。

- 2026-10-09 15时：Claude Code实现同字节NumPy NV12预处理与逐帧预算记录，Codex两板各21项检查及X5 77帧配对输出通过。35帧短测含每帧缩放达到2.9972/4.9959fps；公开图双手点/分数与旧输出相同。仅实验兼容，不代表真实摄像头/婴儿质量，未改生产。

- 2026-10-09 13时：Claude Code实现在场输入新鲜度包装层，Codex两板各52项合成回归及56步冻结回放通过。poll到达超时将缓存状态转unknown，保留源时间水位防回放旧证据；周期调用及真实流尚未接入，不授权停录或改生产服务。

- 2026-10-09 11时：Claude Code实现公开NV12缩放控制与坐标逆映射，Codex独立验收两板各14项检查和X5三轮双模型BPU短测。缩放后公开图两手均有21点，原尺寸仍过滤一手；一次预处理约0.46秒未计入回放fps，不能宣称实时输入验收。源码/报告本地累计，未改生产或新建PR。

- 2026-10-09 07至09时：X5公开图自动手框→单手21点双模型BPU链路通过3/5fps短测，两板各5项隔离预检通过。另一手因官方扩展ROI297px超255px限制被过滤；初次消息赋值仅约1fps的失败限制及修复保留。未启用语义事件或生产部署。

- 2026-10-09 05时触发／07时执行：Claude Code实现presence三态时序门控v0.1，Codex独立验收两板各19项合成契约，另18项既有哭声/视觉保护回归通过。缺失身份或离开证据、镜头移动、未知和时间断层不累计确认；始终继续录像。上游宝宝识别、事件区间与真实质量仍待验，未启用停录或新生产模型。

- 2026-10-09 03时：Claude Code交付并修复X5手部热图输入/解码实验；Codex以官方公开图双ROI实测6次BPU调用，灰图3次回归，解码与独立官方数值方法一致、与打包节点42点日志差异小于0.001。两板各9项解码检查及15项原生错误输入检查通过；不启用手口/玩耍或生产模型。

- 2026-10-09 01时：Claude Code实现实验哭声融合v0.2相机稳定/ROI有效门控；Codex在O6N/X5各独立验证18项融合/几何契约。同一缺失元数据合成样例由视听候选变为不触发，强音频保持独立。未部署新模型、相机控制或生产事件；采集PID/重启计数不变。详见validation-camera-gate.md。

- D-20261009-01：两板DSH及独立Node／配置／定时服务已卸载，改为官方Claude Code 2.1.293＋阿里qwen3.8-max；真实CLI、受限文件工具和两板受控健康服务部署通过。Claude Code执行、Codex独立验收，以本地Markdown交接，飞书按日／阶段同步。健康专项17项通过，全仓110项108通过2跳过；录像PID与重启计数不变。EMEET PIXY跟随仍待HID权限、分块实现及场景验收。

- D-20261008-01：用户授权X5新接入专用2TB USB盘使用前格式化；目标核验后完成ext4、UUID绑定、fstab及重新挂载，X5从waiting_disk转为持续采集。后续接回不重复格式化，冷启动与72小时验收仍待完成。

- 2026-10-08 23时：本地终端回放/逐段标注和不可覆盖修订入口已实现，12项新检查通过；真实3份模板仅核对来源、0人工标签。实盘合成播放/保存成功；全仓94项92通过2跳过，不启用语义事件或新服务。

- 2026-10-08 日汇总：X5手模型ROI专用入口完成3次合成BPU调用，原通用接口失败原因得到验证；真实手部质量及版本警告未解决。全仓82项80通过2跳过；算法与设备运行阶段分开批量发布草稿，未合并或启用事件。

- 2026-10-08 19时：Hand Landmarker公开原图/镜像各检出2手、黑图0；8次静态图合成时序调用及两子网CPU检查完成，新增4项几何门控测试通过。X5另一个已装TROS手模型加载通过但通用推理失败，需ROI接口；未验证婴儿手口/吮吸、真实追踪或成功PU调用，生产策略不变。

- 2026-10-08 17时：主码流3段共180.196秒完整音视频解码抽查通过，持续内容校验仍未启用；建立标注契约及3份私有unknown模板，未审阅内容不计负例。全套78项76通过2跳过，未更新模型或事件策略。

- 2026-10-08 15时：两板部署独立每分钟元数据索引（O6N运行、X5等待盘），新轮/失败/超时与录像分离；71项69通过2跳过，X5 worker 8项通过。新增视觉几何质量门控，公开图可提取特征但不提供哭闹/身份确认；算法未启用。

- 2026-10-08 13时：独立合成索引库提交前/后SIGKILL恢复通过，生产录像未中断；同轮主路2秒3/5fps全图/降采样/四象限96次视频Task调用未取得脸证据，公开图正对照通过，仍需可见性真值，不启用融合。

- 2026-10-08 11时：新增一次性SQLite WAL媒体索引，825条重复扫描/文件对账通过，全套59项57通过2跳过；后台未启用。同轮核对Face Task子网络输入/算子，发现全零关键点会产生非有限blendshape，分离点合成控制有限；未启用PU或新事件。

- 2026-10-08 09时：Face Landmarker独立CPU环境完成公开图/黑图对照及IPC源PTS 3/5fps检查；公开图478点/52系数，短IPC40帧均未检出脸，保留unknown，未启用视觉哭闹或PU推理。

- 2026-10-08：新增连续分段只读时间线检查，处理半行/重复/路径/区间异常；真实592条清单及三处183窗音频输入验证。未部署索引服务，不宣称有效监护覆盖。

- 2026-10-08：新增72段ESC-50冻结音频评测（648窗）；基线8正/64负为8/0，宽类别0.1为8/3，保留来源分组与旧漏检限制，不推广阈值。

- 2026-10-08 03时自动验证：追溯官方one-to-one导出分支及二进制节点；同权重双分支＋官方后处理控制完成，公开图六路raw输出一致。残余差异未消除，预编译模型源权重/实际校准链仍未闭合，未启用量化模型或事件。

- 2026-10-08 01时自动验证：15帧官方NV12逐字节对照通过；新增s/m灰边114/127及NV12往返三组CPU控制，保留未匹配框与分数差异。量化质量未验收，不切换生产模型。

- 2026-10-07 23时自动验证：X5 s/m完成真实IPC短视频3/5fps BPU回放；新增源PTS抽样、内存传输/哈希校验、相邻比较与缺失槽位报告。录像服务保持运行，家庭帧/框未外发。

- D-20261007-03：X5 YOLO26 s/m官方模型真实BPU短测通过，新增哈希校验运行器与证据；记录O6N当前NPU驱动绑定失败。算法、设备与加速器验证改为定期并行review，新增逐事件可用性清单。

## Unreleased — device agent and 24-hour product execution

- Added a continuous capture supervisor with disk UUID gating, retry, single-instance locking, bounded health logs and interrupted-session recovery. Capture progress does not establish validated monitoring.
- Added two-node deployment and module documentation; DSH development/operations uses existing provider credentials. Daily sharing remains a local reviewed-draft requirement.
- Upgraded the existing automation to module development/validation every two hours with a daily 20:00 summary.


## Unreleased — multimodal cry strategy (2026-10-07 daily batch)

- Daily batch for existing draft PR #3; 27 local tests passed on 2026-10-07, including seven synthetic fusion checks. Real paired audiovisual quality and accelerator deployment remain unvalidated.
- Added audio class/level diagnostics and an experimental time/quality-gated fusion contract with seven synthetic tests. No real visual cry classifier or fusion accuracy is claimed.
- Reconciled architecture, requirements, ablation/data strategy and batched PR cadence; strong audio remains independent of visible motion.


## Unreleased — CPU algorithm experiments

- Added isolated YOLO26 n/s/m and YAMNet CPU replay experiments, 3–5fps adjacent-box comparison, pinned asset hashes, and research-only public sample results.
- Recorded crying misses and model output differences; no baby-event accuracy, real-time throughput, accelerator support, or recording suppression is claimed.
- Updated D-20261006-03: CPU checks effect/correctness; final deployment targets CIX NPU/X5 BPU without selecting models by CPU speed.
- 20 local checks passed; model data and private replay outputs remain on the 2TB data disk.


## Unreleased — IPC, motion retention and product configuration

- Added private RTSP credential files and an interactive initializer with URL escaping; verified 17 tests on O6N/X5 and a real 5-second capture.
- Reconciled requirements and original Feishu status tables; documented product setup, detailed event algorithms, cloud review candidates and complete TODOs. Confirmed-away recording suppression remains planned.

- Fixed authenticated RTSP capture by removing the unsupported input timeout option; the capture progress watchdog remains active on FFmpeg 4.4 and 8.0.
- Preserve RTSP video and audio bitstreams by default; added finalized segment timelines and optional disk UUID binding.
- Added offline frame-difference motion archives with 10 seconds before/after, independent verified copies, indefinite retention, and read-only expiry review. Incomplete context protects originals.
- Verified both IPC streams on O6N/X5 and bounded O6N recordings on the new 2TB disk; test and hardware evidence are recorded separately.

## 0.1.0 — M0 development baseline

- Added modular USB, RTSP, replay and synthetic capture paths with bounded runs.
- Added encoded segments, manifests, checksums and full decode validation.
- Added storage mount/reserve safeguards and two-calendar-month expiry calculation; no automatic deletion yet.
- Added sanitized requirements, architecture, algorithm/data strategy, roadmap and acceptance matrix.
- Verified ten checks on CIX O6N and RDK X5; verified a bounded USB recording and shared synthetic video decode agreement.
- IPC authenticated capture, inference models, notification workflows, UI and sustained operation remain pending.

## 2026-10-10

开发改回ChatGPT/Codex；新增X5认证内网预览、EMEET内置命令实测和非破坏性RTSP双层保留建议。验收及限制见docs/network-preview.md。

## 公司恢复开发 / D-20261010-04

- USB输入帧率可与录像编码帧率独立配置，保持旧配置兼容。
- PTS回放兼容板卡FFmpeg4.4；Claude入口支持PC现有安装或显式二进制路径。
- 恢复公司X5/PIXY交接、GLM文本入口和每日18:00开发调度；现场失败与待验收项见daily-20261010.md。

## 2026-10-16 用户追加：人员保存与日历

- 单源RAM缓存、3fps固定YOLO26M BPU观察与独立MP4归档；按授权启用约30秒空场候选暂停，有人/unknown恢复，600秒分段与约10秒回填。模板默认关闭，现场质量另验；不删除旧媒体。
- 月历/小时筛选、每日首尾/并集时长/估算容量及真实暂停状态；私网只读限制保留。
- 综合421项板端测试通过，初次重启收尾异常留存，停止顺序修正为父进程先封口。
