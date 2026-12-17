# Changelog

本文件记录 **Babycare** 的所有重要版本演进，遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 与 [语义化版本 (SemVer)](https://semver.org/lang/zh-CN/) 规范。

> 详细的模型迭代历程（V3 → V6 → V7 → V7.1 → V8）、RDK X5 真机 RGB/IR/贝亲基准测试、INT8 量化误差根因分析及完整 64 位 SHA256 校验清单，请移步 **[`docs/BENCHMARKS_AND_EVOLUTION.md`](./docs/BENCHMARKS_AND_EVOLUTION.md)**。

---

## [v2.2.0] - 2026-12-18

**里程碑主题：异构三引擎 BPU 架构（`YOLO26m-Pose` + `V8-YOLO11m-BalCal` + `FaceID`）、18 项端侧可靠性与防误报加固、版本隔离模型仓与模块化文档重构**

### Added（新增）
- **异构三引擎 RDK X5 BPU 视觉流水线（零 ROS2）**：
  - **人体追踪与手腕关键点**：新增 **`YOLO26m-Pose`**（OE `v1.2.8`）BPU 加载器与二阶段确认优先追踪（4.5s 遮挡滑行零 ID 切换），空椅误报较旧版 `YOLOv8s-Pose` 下降 **3×**（11.1% → 3.7%），并实时输出照护者 `#9/#10` 手腕关键点用于手持 HOI 判别。
  - **自训 36 类母婴+家居竞争道具引擎**：新增原生 6-head BPU 推理后端（支持 DFL 64-ch `YOLO11` 与 DFL-free 4-ch `YOLO26`），默认搭载 **`V8-YOLO11m-BalCal`**（18,927 张零泄漏清洗数据 + 12 类 50% RGB / 50% IR 均衡校准，40.0ms），实拍贝亲白盖奶瓶 Stage-1 `0.650`，57 款贝亲 `48px` 极小奶瓶 + 手腕放大召回达 **`98.2% (56/57 · 5/5 国行)`**；同包提供 **`V8-YOLO26m-o2m-BalCal`**（38.1ms）供一行切换。
  - **Pose 手腕引导二轮高清放大 (`pose_wrist_zoom`)**：当 Stage-1 全图未强检出时，依据照护者手腕关键点自动裁剪 `220×220` 局部 ROI 放大至 `640×640` 复检，极小奶瓶召回由 `40.4% → 98.2%`。
  - **完整训练与 8-Gate 硬件验收套件**：在 [`training/nursery_det/`](./training/nursery_det/README.md) 开源数据清洗、Copy-Paste 合成、6-head ONNX 导出、均衡 PTQ 校准及 RDK X5 真机 8 门控自动化验收脚本。
- **历史回溯中心 & 周/月成长趋势**：8088 家长主站新增任意日期历史回溯（前/后一日、有数据日期快选、事件无损 MP4 与 60s 定时抓拍画廊、24h 连续底片）及 7/14/30 天成长趋势图表与 CSV/Markdown 导出。
- **双轨存储与双通道飞书通知**：事件激活无损录像 + 静态/安睡每 60s 高清巡检抓拍双轨留存；拆分即时防刷屏告警与独立成长日报双飞书通道。
- **DeepSeek Auto-Latest 云复盘（可选）**：支持自动发现最新模型与退役模型自愈，延续本地成人人脸高斯打码（Fail-Closed）与日预算熔断保护。
- **版本隔离预编译模型仓（百度网盘）**：发布公开免提取码模型仓（`v7.1` 与 `v8/` 目录独立隔离），附全量 64 位 SHA256 校验码与 1 分钟 RDK X5 部署脚本。
- **模块化文档体系**：拆分本 [`CHANGELOG.md`](./CHANGELOG.md) 与 [`docs/BENCHMARKS_AND_EVOLUTION.md`](./docs/BENCHMARKS_AND_EVOLUTION.md)，保持根 `README.md` 精简清晰。

### Changed（变更与优化）
- **旧版 `DOSOD` 退出生产主线 & UI 标签自动对齐**：生产默认改由自训 **`V8-YOLO11m-BalCal`** 驱动（不再依赖开放词汇 `DOSOD`，原 `DOSOD` 仅保留在代码与 `/etc/babycare/dosod.json` 兼容层作为零训练冷启动降级选项）；8088 状态胶囊、动作卡片、证据文本与 8090 面板自动依据加载模型展示 **`BPU 道具引擎` / `本地 AI 检出...`**，零破坏旧配置与 API 契约。
- **3.5 寸 SPI 床头看板 (`/kiosk`) 轻量化**：移除小屏视频解码开销，升级为今日总览 / 守护动态与脱敏日志 / 3 秒快记 / 板卡与离线配网四页签，并新增切回桌面后的常驻悬浮「🍼 返回看板」胶囊。
- **离线自动配网体验优化**：无网 90 秒自动拉起 `Babycare-Setup-<MAC后4位>` WPA2 热点，`babycare-doctor`、`babycare-wifi guide`、`/wifi` 页与 3.5 寸屏同步展示凭据与连接引导。

### Fixed（修复）
- **18 项系统可靠性与端侧防误报加固**（完整回归用例见 [`tests/test_codex_round2_fixes.py`](./tests/test_codex_round2_fixes.py)）：
  - **时间与睡眠统计真值**：修复服务停机/断电期间把离线时长误计入睡眠（改为启动闭合归 `offline_pct`）；修复跨午夜 12 分钟睡眠被 00:00 截断丢失；修复无明确 `AWAKE` 证据时误计夜醒次数；修复断流恢复后 `still_too_long` 误重置或漏续计。
  - **动作闭环幂等性与防抖**：确认重试零重复写入、改类自动撤回旧记录、忽略自动取消片段 Pin 与标记误报；修复历史补录被窗口去重误拦截、核心喂养/睡眠时间线被高频声学日志挤出截断、重入照护者哭声响应归属错误及 `person_id` 同名冲突。
  - **视频端侧防误报**：投票键由 `group` 细化为 `(group, canonical_label)` 并加入空间连续防抖，杜绝“奶瓶+口水巾”混投；为盲手腕放大增加独立高阈值 `recheck_blind_min_score`（实机 `0.42`）与单宝宝横躺穿戴纸尿裤过滤，并禁止 `cup`/`thermometer`/`high chair`/`bib`/`towel` 生成独立动作卡片——12 段纯宝宝对照视频虚假 `diaper_wet` 卡片由 **`8 → 0` (-100%)**。
- **硬件与网络稳定性修复**：
  - 修复 RDK X5 冷启动时 LightDM 与 `vs-drm` 竞态导致 3.5 寸 SPI 屏偶发黑屏。
  - 修复在 IPv6 优先路由器及 `WPA3-Personal (SAE)` 环境下切换 Wi-Fi 卡死或拿不到 IPv4 地址的问题，补齐切换并发锁与前端超时提示。
  - 修复 `hbm_runtime` 对齐张量截断与 `YOLO26` 导出前 `pt_model.fuse()` 选择 one2one/one2many 头的顺序缺陷。

---

## [v2.1.0] - 2026-12-12

**里程碑主题：Babycare 首个公开开源版本（RDK X5 边缘安全守护与私有化成长底座）**

### Added
- **RDK X5 边缘守护核心**：基于 `go2rtc` 的 20–30 fps 零转码 WebRTC/fMP4 直播、`YOLOv8s-Pose` 常驻视觉门控、4 级级联 `FaceID`（YuNet + `faceID.hbm`）家人陪护统计与 ONVIF 云台防跟人跑偏锁定。
- **多场景声学引擎**：L0 rFFT 自适应底噪省电门控 + `YAMNet` 521 类 7 大居家声景与 4 套哭声方案影子对比。
- **三端交互与运维闭环**：8088 家长主站、8090 局域网运维与婴儿床 ROI 标定面板、3.5 寸微雪 SPI 触控屏独立驱动库（`third_party/rdk-lcd35f/`）与一键体检 CLI（`babycare-doctor`）。
- **开源工程基建**：一键装机脚本（`scripts/quickstart.sh`）、`Makefile`、`docs/QUICKSTART.md`、完整单元测试与 GitHub Actions CI。

---

## [v1.x – v2.0.0] - 2026-10 ~ 2026-12-11（历史探索与内部验证期）

- 完成 RDK X5 单板全本地化原型验证（USB 摄像头 → RTSP/ONVIF IPC 迁移、2TB 外接硬盘存储策略、SQLite WAL 事件日志与 24h 100% 时间闭合底座）。
- 完成早期纯 CPU/BPU 并行流水线验证、声学时钟与帧队列审计、4 级人脸质量过滤原型及早期 `DOSOD` 开放词汇道具探测实验。
- 早期 2026-10 详细逐日研发流水日志已完整归档至 **[`docs/CHANGELOG_ARCHIVE_2026_10.md`](./docs/CHANGELOG_ARCHIVE_2026_10.md)**，阶段性验证档案保留在 [`docs/`](./docs/) 目录供溯源参考。
