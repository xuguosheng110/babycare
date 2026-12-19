# Changelog

本文件记录 **Babycare** 的所有重要版本演进，遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 与 [语义化版本 (SemVer)](https://semver.org/lang/zh-CN/) 规范。

> 详细的模型迭代历程（V3 → V6 → V7 → V7.1 → V8）、RDK X5 真机 RGB/IR/贝亲基准测试、INT8 量化误差根因分析及完整 64 位 SHA256 校验清单，请移步 **[`docs/BENCHMARKS_AND_EVOLUTION.md`](./docs/BENCHMARKS_AND_EVOLUTION.md)**。

---

## [v2.2.1] - 2026-12-20

**补丁主题：3.5 寸床头屏全链路疾速升级（25 MHz 16-bit 2D 局部 SPI + 22 MB 原生 GTK3/Cairo 看板 + 4.8 ms 触控响应）与照护视角重塑**

### Added（新增）
- **原生零浏览器 3.5 寸床头看板 (`accessories/spi_lcd35f/kiosk_native.py`)**：默认替代 257 MB WebKit2GTK，实机仅占 **`22.0 MB`** 内存（降 **11.7×**）；四页离屏 `cairo.ImageSurface` 预渲染缓存（切页拷贝 **`0.94 ms`**、按键高亮 **`0.70 ms`**），导航/子页签/软键盘按键采用 `button-press-event` 按下即切，全矢量 Cairo 图标零 Emoji 缺字方框，自动隐藏全屏鼠标指针，内置单实例 Unix Socket 防止桌面快捷方式叠开重复窗口（保留 `--engine webkit` 兼容回退）。
- **照护者 + 网络双视角 480×320 床头界面**：
  - 后端 `/api/status` 新增 **24 小时跨午夜 `last_care`** 字段（凌晨 3 点也能准确计算距上次喂奶/换片时长）。
  - 首页重塑为「宝宝实时状态 + 持续时长 + 情景一键按钮（消警/确认/记一笔）+ 跨午夜距上次喂奶/换片双卡（超时柔和提醒）+ 今日睡眠/哭闹抱离/守护与网络三联条」，顶栏新增一键直达触控配网的 Wi-Fi/热点状态胶囊。
  - 「动态」页新增 **屏上 1 秒确认 AI 照护候选**（`瓶喂90 / 亲喂 / 尿湿 / 大便 / 抱哄 / 忽略`），半夜无需找手机即可闭环入库。
- **独立驱动库 `third_party/rdk-lcd35f` 升级至 `v1.1.0`**（合入 PR #1 并叠加底层提速）：
  - **GT911 原生按下直传**：通过精确匹配 `WM_WINDOW_ROLE=rdk-touch-direct` 仅对全屏看板即刻上报按下（空闲轮询 `5 ms` / 直传 `3.5 ms`），完整保留 XFCE 桌面图标长按右键与悬浮「`◀ 返回看板`」胶囊手势。
  - **25 MHz 16-bit 2D 紧包围盒 SPI + `XDamage` 零等待唤醒**：默认 25 MHz 16-bit RGB565 传输、紧包围盒 `(x0..x1, first..last)` 且优先刷新底部 `y=260..320` 触控区、480×320 1:1 零 `pixman` 直转、`SIGUSR2` 流量统计，并附 `/etc/tmpfiles.d/rdk-lcd35f-debug.conf` 静音 kernel 6.1 `spidev` 刷屏日志。

### Fixed（修复）
- **根治 `xfwm4` 软合成器导致 `XDamage` 丢事件卡顿（`>600–1500 ms → 4.8 ms`）**：在 `xfce-touch-tune.sh` 与开机预检 drop-in 中永久关闭 `xfwm4 /general/use_compositing=false`，并将 `rdk-lcd35f` / `babycare-kiosk` 提升至 `Nice=-5` 防止被后台 AI 推理抢占；实机 6 连切端到端 `Tap -> XDamage` 延迟由 4/5 超时降至中位数 **`4.8 ms`**。
- **同步优化 Web 预览版 `babycare/kiosk.html`**：全面替换为内联矢量 SVG 图标根除无 Emoji 字体环境缺字方框，补齐深/浅色主题按压反馈与屏上待确认卡片。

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
