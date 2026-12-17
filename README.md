<div align="center">

<img src="./docs/assets/hero-banner.jpg" alt="Babycare — Offline-First Edge AI Newborn Safety & Growth Companion" width="100%" />

<br />

<h1>🍼 Babycare</h1>

<p>
  <strong>100% 局域网私有化 · 边缘 AI 新生儿安全守护与数据驱动成长陪伴系统</strong><br />
  <sub>Offline-First Edge AI · Newborn Safety Guard, Multi-Modal Perception &amp; Longitudinal Growth Companion</sub>
</p>

<p>
  <a href="https://github.com/xuguosheng110/babycare/actions/workflows/test.yml"><img src="https://img.shields.io/github/actions/workflow/status/xuguosheng110/babycare/test.yml?branch=main&style=flat-square&logo=githubactions&logoColor=white&label=CI%20Tests" alt="Core Tests" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-0d9488?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Hardware-RDK%20X5%2010%20TOPS%20BPU-4f46e5?style=flat-square&logo=arm&logoColor=white" alt="RDK X5 BPU" />
  <img src="https://img.shields.io/badge/Privacy-100%25%20LAN%20Offline--First-059669?style=flat-square&logo=shield&logoColor=white" alt="100% LAN Offline" />
  <img src="https://img.shields.io/badge/Vision-YOLO26m--Pose%20%2B%20V8%2FV7.1%20Nursery%20BPU-0284c7?style=flat-square" alt="YOLO26m-Pose + V8/V7.1 Nursery BPU" />
  <img src="https://img.shields.io/badge/Models-Baidu%20Netdisk%20V7.1%20%2F%20V8-2563eb?style=flat-square" alt="Baidu Netdisk V7.1 / V8" />
  <img src="https://img.shields.io/badge/Cloud%20AI-DeepSeek%20Auto--Latest%20(Optional)-7c3aed?style=flat-square" alt="DeepSeek Auto-Latest" />
</p>

<p>
  <a href="#-为什么选择-babycare">✨ 为什么选它</a> &nbsp;·&nbsp;
  <a href="#-边缘-ai-全栈算法引擎与-v71-演进">🧠 AI 算法与架构</a> &nbsp;·&nbsp;
  <a href="#-模型与复现资料下载百度网盘--sha256">📦 模型与资料下载</a> &nbsp;·&nbsp;
  <a href="#-实机硬件与-3d-打印桌面套件">🧰 实机套件</a> &nbsp;·&nbsp;
  <a href="#-5-分钟极速上手">🚀 5 分钟上手</a> &nbsp;·&nbsp;
  <a href="#-无网自动热点配网零串口搬家即用">📶 无网自动配网</a> &nbsp;·&nbsp;
  <a href="#-演进蓝图从单床守护到具身陪伴生态">🗺️ 演进蓝图</a> &nbsp;·&nbsp;
  <a href="./docs/QUICKSTART.md">📖 装机手册</a>
</p>

</div>

---

> [!IMPORTANT]
> **安全与非医疗声明**：Babycare 面向家庭日常照护辅助、作息节律记录与成长趋势分析，**不构成医疗器械、医学诊断或窒息 / SIDS 防护承诺**；安全看护请始终以监护人现场照看为准。所有云端日报与多模态复核均默认关闭，启用后强制执行 **本地成人人脸高斯打码（Fail-Closed）+ 30 分钟私密时段硬跳过 + 日预算封顶熔断**。

---

## 📊 RDK X5 实机实测表现（24/7 长期运行 · V7.1 生产版）

| ⚡ 原生直播延迟与帧率 | 🤖 整机 BPU 占用与温控 | 🍼 V7.1 母婴道具精度 (真机 BPU) | 🔇 声学门控省电率 | 💾 2TB 硬盘与离线韧性 |
| :---: | :---: | :---: | :---: | :---: |
| **20–30 fps 零转码**<br /><sub>WebRTC / fMP4 直通 · 0% X5 转码</sub> | **~20–24% BPU · ~41°C**<br /><sub>YOLO26m-Pose + V7.1-YOLO11m + FaceID</sub> | **贝亲 48px+放大 98.2% (56/57)**<br /><sub>水杯/保温杯误报 3.8% · 空椅 0.0%</sub> | **跳过 75%–90% 推理**<br /><sub>L0 rFFT 自适应底噪 + 521 类 YAMNet</sub> | **事件无损 + 60s 抓拍**<br /><sub>0 公网暴露 · 断网 90s 自动启热点</sub> |

---

## ✨ 为什么选择 Babycare？

市面上大多数商用婴儿监护器停留在 **“上传云端 + 简单画面移动侦测 + 疯狂误报”**；而 Babycare 围绕 **「守护宝宝安全的每一天，用连续沉淀的真实数据驱动科学监护、抚养与长期陪伴」** 从底层重新设计：

| 维度 | 传统云端婴儿监护器 | 🍼 Babycare（边缘 AI 家庭私有底座） |
| :--- | :--- | :--- |
| **数据隐私** | 视频/声音上传厂商云服务器，付费订阅 | **100% 局域网私有存储**（本地 SQLite + 外接 2TB 硬盘），拔掉外网全功能照跑 |
| **抗误报能力** | 光影变化、空椅子、红外噪点频繁狂报 | **四层视觉防误报**（骨骼验真 + 静物自学习 + 4.5s 追踪滑行 + 夜视降噪）+ 声学自适应底噪 |
| **声音理解** | 仅音量分贝报警，分不清哭声和开门声 | **YAMNet 521 类零额外算力** 同步追踪 **7 大居家/母婴声景** + **4 套哭声方案影子对比** |
| **细粒度照护** | 只能看画面，不知道谁哄的、喂了几次 | **4 级 FaceID 家人陪护统计** + **二轮高清 DOSOD 奶瓶/换片道具识别** + 家长 1 秒闭环确认 |
| **成长复盘** | 碎片报警消息，看完即忘 | **24h 100% 诚实时间闭合** + **历史回溯中心** + **日 / 周 / 月成长趋势** + **DeepSeek 自动最新模型复盘** |
| **多环境迁移** | 换个 Wi-Fi 或去月子中心就得重配绑定 | **无网 90 秒自动拉起热点**，手机或 **3.5 寸床头触控屏** 零串口一键切换新 Wi-Fi |

---

## 🌱 核心理念：从“安全守护”到“数据驱动的成长陪伴”

```mermaid
flowchart LR
  L1["🛡️ L1 全天候安全守护<br/>20-30fps 零转码直播 · 实时追踪<br/>7大声景 · 云台防跑偏 · 分道防刷屏告警"]
  L2["📅 L2 分时段实时分析与日汇总<br/>24h 100%时间闭合 · 睡眠/夜醒归并<br/>奶量/尿便/哭闹/家人到场延迟 · AI复盘"]
  L3["📈 L3 周 / 月成长趋势洞察<br/>历史任意日期一键回溯 · 连睡爬坡曲线<br/>夜醒收敛 · 奶量节律 · 儿保随访档案"]
  L4["🤖 L4 科学抚养与具身陪伴<br/>月龄自适应抚养模型 · 端侧动作微调<br/>多房间多机位融合 · 陪伴小车/机器人"]

  L1 --> L2 --> L3 --> L4
```

---

## 🧠 边缘 AI 全栈算法引擎与 V7.1 演进

Babycare 采用 **“廉价门控前置 → 3 引擎 BPU 协同感知 → Pose 手腕引导二轮高清放大 → 同标签空间连续防抖 → 幂等语义归并”** 的分层架构，把 RDK X5 的 10 TOPS `bayes-e` BPU 算力用在刀刃上：

| 模块 | 核心模型 / 算法 | 运行单元 | 触发策略 | 本轮核心优化与解决的实际痛点 |
| :--- | :--- | :---: | :--- | :--- |
| **原生满帧直播** | `go2rtc` WebRTC → fMP4 → MJPEG | 硬件零转码 | 按需透传 20–30fps | 手机毫秒级低延迟预览，0% 抢占板端 CPU/BPU |
| **人体追踪与手腕 HOI** | **`YOLO26m-Pose`**（OE 1.2.8，49.7ms）+ 二阶段确认优先追踪 | **RDK X5 BPU** + CPU | 3 fps 常驻门控 | 替代旧 `YOLOv8s-Pose`，空椅误报降 3×（11.1%→3.7%）；新增 4.5s 遮挡滑行（0 ID 切换）并实时输出 COCO `#9/#10` **手腕关键点** 驱动手持 HOI 判别 |
| **36 类母婴道具引擎** | **`V7.1-YOLO11m-BalCal`**（36 类自训 6-head，44.9ms，无 ROS2） | **RDK X5 BPU** | 有人 / 运动突发 / 哭声 | **12 类×10 图（50% 日间/50% 红外）均衡校准 + `max-percentile=0.99995` PTQ**；含 `thermos` / `tissue box` / 15 类常见家居显式竞争防误报 |
| **Pose 手腕二轮放大** | `pose_wrist_zoom` (`220×220` 局部 ROI) + 同标签空间防抖 | **RDK X5 BPU** + CPU | Stage-1 未强检出时按需 | 利用 `YOLO26m-Pose` 手腕坐标自动裁剪放大至 640×640 复检，**57 款贝亲 48px 极小奶瓶召回由 40.4% → 98.2% (56/57)**；投票键细化为 `(group, canonical_label)` + 空间跳变门限，杜绝“奶瓶+口水巾”混投误报 |
| **4 级家庭人脸** | `YuNet` 5 点对齐 + `faceID.hbm` | CPU + **X5 BPU** | 有人时 ≤1 fps | 识别爸妈/外婆/月嫂等 10 类角色，隔离同名角色 `person_id`、修复重入照护者哭声响应归属与 `baby_seen` 过滤 |
| **睡眠与门控 FSM** | 滞回滑窗 + 跨午夜睡眠拼接 + 严格 `AWAKE` 醒次判定 | CPU | 多帧时间窗 | 四重硬条件判入睡；修复关机断流时长误算入睡眠（改归 `offline_pct`）、跨午夜 12 分钟睡眠防切丢、无 `AWAKE` 证据不计伪夜醒、断流恢复自动续计 `still_too_long` |
| **多场景声学分析** | L0 rFFT 频带门控 + `YAMNet` (521 类) | CPU (TFLite) | 超过动态底噪唤醒 | 省 75%–90% 算力；并行追踪 **7 大居家声景** + **4 套哭声方案影子对比** |
| **动作闭环与云复盘** | 幂等动作确认 + **DeepSeek Auto-Latest**（可选） | 本地 SQLite + 可选云端 | 1 秒确认 / 按需复核 | 确认重试零重复、改类自动撤回旧记录、忽略自动取消 Pin 与标误报；支持历史补录、时间线核心记录永不被声学日志挤掉 |

### 全栈系统与算法协同架构（V7.1）

```mermaid
flowchart TB
  subgraph SRC["📷 感知输入与本地存储"]
    IPC["RTSP / ONVIF 云台 IPC<br/>20-30fps 视频 + 16kHz 音频"]
    DISK["外接 2TB 硬盘 /mnt/babycare-data<br/>事件无损 MP4 + 60s 静态抓拍"]
  end

  subgraph BPU["⚡ RDK X5 10 TOPS BPU 三引擎视觉流水线（零 ROS2）"]
    G2R["go2rtc 本地流枢纽<br/>RTSP :8554 · WebRTC :8555"]
    POSE["引擎 1 · YOLO26m-Pose (49.7ms)<br/>17点骨骼验真 · 2阶段追踪(4.5s滑行)<br/>输出照护者手腕坐标 #9/#10"]
    NUR_S1["引擎 2 · V7.1-YOLO11m-BalCal (44.9ms)<br/>36类母婴+家居竞争 · 12类均衡红外校准<br/>Stage-1 全图宽召回"]
    NUR_S2["Stage-2 手腕引导高清放大 (pose_wrist_zoom)<br/>按手腕坐标裁剪 220x220 放大复检<br/>48px 贝亲小奶瓶 57.9% -> 98.2%"]
    HOI["HOI 空间过滤 + 同标签连续投票<br/>(group, canonical_label) 杜绝跨道具混投<br/>+ 6h 静态椅/桌杯自学习黑名单"]
    FACE["引擎 3 · 4级 FaceID (YuNet + faceID.hbm)<br/>10类家人角色 · person_id 隔离 · 哭声响应计时"]
  end

  subgraph CORE["🧠 声学 · 状态机 · 幂等成长数据底座"]
    AUD["声学引擎 (CPU)<br/>L0 自适应底噪 rFFT -> YAMNet 521类<br/>7大居家声景 + 4套哭声影子验证"]
    FSM["Gate / Sleep / Action FSM<br/>停机自动闭合(绝不把断电算睡眠)<br/>跨午夜睡眠拼接 · 严格 AWAKE 计醒<br/>断流恢复自动续计 still_too_long"]
    VER["三层动作确认 & SQLite WAL 底座<br/>幂等确认/改类撤回/忽略去Pin<br/>历史补录防误拦 · 核心时间线零截断"]
    AP["离线自动配网 babycare-wifi-ap<br/>无网 90s 自动拉起 WPA2 热点"]
  end

  subgraph UX["📱 双端交互、运维与可选通道"]
    P8088["8088 家长主站（手机 / PC）<br/>20fps 直播 · 历史回溯 · 3秒快记 · 周/月趋势 · BPU遥测"]
    LCD["3.5寸 SPI 床头看板 (/kiosk)<br/>零视频解码 · 今日总览 · 脱敏日志 · 悬浮返回胶囊"]
    P8090["8090 标定与运维面板<br/>人脸库 · 婴儿床 ROI · 参数热回滚"]
    OUT["可选外发（默认关闭）<br/>飞书告警/日报双通道 · DeepSeek Auto-Latest（人脸打码）"]
  end

  IPC --> G2R
  G2R --> POSE
  G2R --> AUD --> FSM
  POSE -->|"人物框 + 手腕坐标"| NUR_S1
  POSE -->|"Stage-1 未强检出时引导裁剪"| NUR_S2
  NUR_S1 --> HOI
  NUR_S2 --> HOI
  POSE --> FACE --> FSM
  HOI --> VER
  POSE --> FSM --> VER
  FSM --> DISK
  G2R ==>|"WebRTC / fMP4 满帧零转码直通"| P8088
  VER --> P8088
  VER --> LCD
  VER --> P8090
  VER -.->|"脱敏统计 / 本地人脸打码帧"| OUT
  AP -.-> P8088
  AP -.-> LCD
```

### 🔬 RDK X5 真机算法赛马与本轮关键优化（1,136 去重 OOD + 57 款贝亲实测）

全部数据均在 **RDK X5 实体 BPU (`bayes-e`, `score_thr=0.28`)** 上实测，评测集经去重零泄漏筛查（`eval_screened.json`，1,136 张），官方贝亲产品图（57 款）**严格仅作评估、零进入训练**：

| 模型版本（RDK X5 原生 `.bin`） | BPU 延迟 | 奶瓶 (RGB / IR) | 配方奶粉 (RGB) | 5 类家居 (RGB) | 水杯/保温杯误报 (↓) | 空椅误报 (↓) | 57 款贝亲 `48px` Stage-1 | 57 款贝亲 `48px` + 手腕放大 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `V6-YOLO11s`（极速低功耗版，9.9 MB） | **15.9 ms** | 71.5% / 44.4% | 92.0% | 75.8% | 5.3% | **0.0%** | 31.6% (18/57) | 80.7% (46/57) |
| `V7.1-YOLO26m-o2m-BalCal`（均衡校准，20.0 MB） | 42.3 ms | 72.3% / 53.8% | 86.0% | 77.4% | 4.5% | 2.5% | 66.7% (38/57) | 87.7% (50/57) |
| `V7-YOLO11m`（原校准版，20.2 MB） | 44.9 ms | 75.4% / 56.2% | 92.0% | 80.0% | 4.5% | **0.0%** | 40.4% (23/57) | 91.2% (52/57) |
| **`V7.1-YOLO11m-BalCal`（12 类均衡校准，20.2 MB）** | 44.9 ms | 75.4% / 58.5% | **96.0%** | 81.1% | **3.8%** | **0.0%** | 57.9% (33/57) | 98.2% (56/57 · 4/5国行) |
| **`V8-YOLO26m-o2m-BalCal`（18.9k 清洗·无DFL，20.1 MB）** | **38.1 ms** | 73.1% / 55.4% | 76.0% | 74.2% | 7.1% | 2.5% | 56.1% (32/57) | 91.2% (52/57 · 5/5国行) |
| 🏆 **`V8-YOLO11m-BalCal`（18.9k 清洗+小目标，20.2 MB）** | 40.0 ms | **79.2% / 59.2%** | 92.0% | **82.1%** | **4.5%**<sub>@0.35</sub> | **0.0%**<sub>@0.35</sub> | **75.4% (43/57)** | **98.2% (56/57 · 5/5国行)** |

> **关键工程发现（全部已在代码与导出脚本中固化）**：
> 1. **为什么 GPU FP32 上 `YOLO26m` 更强，但 RDK X5 BPU 生产主线选 `YOLO11m`（而 Pose 选 `YOLO26m-Pose`）？** 同在 18,927 张 `yolo_dataset_v8` 与完全同一套 120 张 50% RGB / 50% IR 均衡校准集下，`V8-YOLO26m` 的 GPU FP32 `mAP50=0.5633`（高于 `V8-YOLO11m` 的 `0.5548`）；但在 RDK X5 `bayes-e` INT8 量化后，`YOLO26m` 无 DFL 的 4 通道直出头与更高分类激活量程（`30.97` vs `18.88`）导致 `cls_80/40/20` L1 量化误差比 `YOLO11m` 高出 **+35%～+54%**（`1.05–1.20` vs `0.78–0.87`）。因此实体板卡上 **`V8-YOLO11m-BalCal`** 全面领先（日间奶瓶 `79.2%` vs `73.1%`、实拍贝亲白盖奶瓶 Stage-1 `0.650` vs 漏检、48px 贝亲 S1 `75.4%` vs `56.1%`、家居 `82.1%` vs `74.2%`、5/8 硬门控）；而单类人体骨骼 **`YOLO26m-Pose`**（官方校准）量化无压力且空椅误报比 YOLOv8s-Pose 低 3×，形成 **「`YOLO26m-Pose`（骨骼+手腕）+ `V8-YOLO11m-BalCal`（36 类道具）」的最佳异构组合**！`V8-YOLO26m-o2m-BalCal`（纸尿裤 IR `60.2%`、安抚奶嘴 RGB `100%`）同步保留在 `v8/` 包与板端供一行切换。
> 2. **V8 数据集净化 + 38–108px 小目标 Copy-Paste（18,927 张零泄漏训练）**：剔除 44 张近重复、净化 **1,734 处高重叠冲突脏框**（`cup/bottle|thermos` 682、`diaper|person` 406、`baby bottle|person` 312、`bed|crib` 186）并补采 530 张玻璃/白盖奶瓶、温奶器、尿布台与透明水杯硬负样本，线上推荐 `V8-YOLO11m-BalCal @ score_threshold=0.33`。
> 3. **18 项系统可靠性与视频端侧防误报加固**：涵盖停机断电不误算睡眠、跨午夜睡眠拼接、动作确认幂等撤回、同标签空间连续防抖、`pose_wrist_zoom` 盲放大独立门限（`recheck_blind_min_score`）与被动道具独立卡片屏蔽——实测 12 段纯宝宝爬行/睡眠对照视频虚假 `diaper_wet` 卡片由 `8 → 0`（详见 [`tests/test_codex_round2_fixes.py`](./tests/test_codex_round2_fixes.py)）。

---

## 📦 模型与复现资料下载（百度网盘 · 版本隔离 · SHA256 校验）

为保持 Git 仓库轻量与开源合规，预编译 RDK X5 BPU `.bin` 模型、6-head FP32 `.onnx`、PyTorch 微调权重 `.pt`、OpenExplorer `v1.2.8` 编译配置及真机验收报告统一托管在 **百度网盘**（后续 **V8** 等新版本按版本号独立目录隔离，互不覆盖）：

- **🔗 百度网盘公开下载目录（`babycare_release`，免提取码 / 永久有效）**：
  **<https://pan.baidu.com/s/5GCW0t0hullM4NdQcmhEXEQ>**

> [!NOTE]
> **合规与隐私声明**：网盘资料包**不包含**任何家庭私有照片、API Key、路由器密码或无再分发授权的第三方品牌官网图，所有权重与脚本均可安心复现与二次微调。

### V7.1 资料包清单与 SHA256 校验码（按需下载）

| 文件名 | 大小 | 用途与内容说明 | SHA256（前 16 位） |
| :--- | :---: | :--- | :---: |
| **`babycare_rdk_x5_v7.1_assets.zip`** | 240.2 MB | 一键完整包（含下方全部 BPU/ONNX/PT/脚本与验收报告） | `7c81a7f9279806f6` |
| **`01_RDK_X5_BPU_Champion_V7.1_YOLO11m_BalCal.zip`** | 17.7 MB | 🏆 **RDK X5 开箱即用冠军包**（`V7.1-BalCal.bin` + 36 类词表 + PTQ YAML） | `43690db13281a6b3` |
| `02_RDK_X5_BPU_Alt_V7_YOLO26m_and_V6_YOLO11s.zip` | 26.1 MB | 🥈 备选双 BPU 模型（`V7-YOLO26m-o2m` + 15.9ms 极速 `V6-YOLO11s`） | `c22407d2c7161621` |
| `03_PyTorch_Weights_Scripts_and_Reports_V7.1.zip` | 35.6 MB | `best.pt` 微调权重 + 训练/导出/验收脚本 + 真机 JSON 报告 | `0cc645bb9db2d0b3` |
| `04_ONNX_V6_YOLO11s_6head_BPU.zip` | 31.1 MB | `V6-YOLO11s` 6-head FP32 ONNX（适配 RKNN/TRT/自编译） | `90b5ac02c57ba6fc` |
| `05_ONNX_V7_YOLO11m_6head_BPU.zip.part1` / `.part2` | 32.1 MB×2 | `V7-YOLO11m` 6-head FP32 ONNX 分卷（`cat part1 part2 > out.zip` 合并） | `c28ef517` / `cd097db7` |
| `SHA256SUMS.txt` & `00_README_AND_DEPLOY.md` | < 4 KB | 完整 64 位 SHA256 校验清单与离线部署说明 | `e121a9819bc7a6cc` |

### V8 版本隔离资料包清单（独立目录 `v8/`，按需选用）

| 文件名（位于 `v8/` 目录） | 大小 | 用途与内容说明 | SHA256（前 16 位） |
| :--- | :---: | :--- | :---: |
| **`01_RDK_X5_BPU_V8_YOLO11m_BalCal.zip`** | 17.7 MB | 🏆 **V8 贝亲/小目标冠军 BPU 包**（`40.0ms`，实拍白盖奶瓶 Stage-1 `0.650`，5/5 国行贝亲） | `81b43cacfefe6248` |
| `02_PyTorch_Weights_Scripts_and_Reports_V8.zip` | 35.6 MB | `V8 best.pt` + 1,734 冲突清洗/补采/训练脚本 + 真机 JSON 验收报告 | `74da26ea94074a1a` |
| `03_ONNX_V8_YOLO11m_6head_BPU.zip` | 64.3 MB | `V8-YOLO11m` 6-head FP32 ONNX（供自定义编译/跨平台移植） | `c97e6a3c2d4b8ecf` |
| `04_RDK_X5_BPU_V8_YOLO26m_o2m_BalCal.zip` | 17.9 MB | 🥈 `V8-YOLO26m-o2m` 备选 BPU 包（`38.1ms`，纸尿裤 IR `60.2%` / 奶嘴 RGB `100%`） | `14c024bb1e11d5c3` |
| `00_README_V8.md` & `SHA256SUMS.txt` | < 4 KB | V8 双架构赛马对比指引与完整 64 位校验码 | `1adfc388f071035a` |

### 1 分钟快速复现部署（RDK X5）

```bash
# 1. 下载 01_RDK_X5_BPU_Champion_V7.1_YOLO11m_BalCal.zip 并校验后解压部署
unzip 01_RDK_X5_BPU_Champion_V7.1_YOLO11m_BalCal.zip -d /tmp/v71
sudo mkdir -p /opt/babycare/models/nursery
sudo cp /tmp/v71/babycare_nursery_v7_yolo11m_balcal_bayese_640x640_nv12.bin /opt/babycare/models/nursery/
sudo cp /tmp/v71/nursery_v7_vocab.json /opt/babycare/models/nursery/
sudo chown -R babycare:babycare /opt/babycare/models/nursery

# 2. 在 /etc/babycare/dosod.json 指向 V7.1 冠军模型并开启 Pose 手腕引导 220px 放大：
#    "model_path": "/opt/babycare/models/nursery/babycare_nursery_v7_yolo11m_balcal_bayese_640x640_nv12.bin",
#    "vocab_path": "/opt/babycare/models/nursery/nursery_v7_vocab.json",
#    "recheck_min_crop_px": 220

# 3. 重启守护服务并一键全链路体检
sudo systemctl restart babycare-gate
cd /opt/babycare/app && sudo -u babycare python3 -m babycare.doctor
```

> 完整的从零训练、ONNX 6-head 导出、OpenExplorer `v1.2.8` 均衡校准编译及 RDK X5 硬件验收流程，详见 **[`training/nursery_det/README.md`](./training/nursery_det/README.md)**。

---

## 📱 多端极简分工（细节看手机 · 夜间看床头屏）

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>🌐 手机 / PC 家长主站 <code>:8088</code></h3>
      <ul>
        <li><b>原生满帧直通直播</b>：WebRTC / fMP4 零转码 + AI 追踪/人脸/二轮复检道具框叠加</li>
        <li><b>历史记录回溯中心</b>：前一天/后一天、有数据日期快选、全量无损录像与 60s 抓拍画廊</li>
        <li><b>3 秒夜间快记</b>：喂奶 ml、尿湿/大便性状、30 分钟私密模式、支持 5 秒撤销</li>
        <li><b>周 / 月成长趋势</b>：7 / 14 / 30 天可视化图表，点日期行直达当天回放，支持 CSV/MD 导出</li>
        <li><b>硬件与开发日志</b>：BPU/温度/内存/磁盘监控 + 脱敏 journald 日志导出</li>
      </ul>
    </td>
    <td width="33%" valign="top">
      <h3>📟 3.5 寸床头触控看板 <code>/kiosk</code></h3>
      <ul>
        <li><b>零视频解码开销</b>：专为床头小屏优化，不拉流不发热、夜间柔和不刺眼</li>
        <li><b>4 大触控页签</b>：今日总览 / 守护动态与脱敏日志 / 3 秒大按钮快记 / 板卡与配网</li>
        <li><b>悬浮返回胶囊</b>：切回桌面后屏幕角落常驻「🍼 返回看板」置顶胶囊，一点即回</li>
        <li><b>屏上离线配网</b>：无网自动弹出热点凭据条，内置软键盘无需手机即可连新 Wi-Fi</li>
        <li><b>独立驱动复用</b>：底层 ST7796S + GT911 独立封装在 <a href="./third_party/rdk-lcd35f/"><code>third_party/rdk-lcd35f</code></a></li>
      </ul>
    </td>
    <td width="33%" valign="top">
      <h3>⚙️ 运维与标定面板 <code>:8090</code></h3>
      <ul>
        <li><b>婴儿床 ROI 框选</b>：可视化鼠标拖拽标定婴儿床安全睡眠区</li>
        <li><b>10 类家庭人脸库</b>：实时抓拍或照片入库，自动评估清晰度与偏航角</li>
        <li><b>参数可视化调优</b>：感知、声学、睡眠、DOSOD、人脸参数在线修改 + 一键回滚</li>
        <li><b>多场景配置档案</b>：家中 / 月子中心一键切换，支持 MAC 寻址防 IPC 漂移</li>
        <li><b>局域网密码保护</b>：本地 <code>0600</code> 密钥登录，严禁公网访问</li>
      </ul>
    </td>
  </tr>
</table>

---

## 🧰 实机硬件与 3D 打印桌面套件

<div align="center">
  <img src="./docs/assets/hardware-setup.jpg" alt="Babycare Hardware Kit — Pan-Tilt IPC Camera, 3D-Printed babycare RDK X5 Stand with 3.5-inch Display, RDK X5 SBC & 2TB Storage" width="96%" />
  <br />
  <sub>桌面开源套件一览：云台 IPC 摄像头 · 定制 3D 打印 <code>babycare ● RDK X5</code> 3.5 寸床头屏支架 · RDK X5 (10 TOPS BPU) &amp; 镂空散热背板 · 2TB 本地存储盘</sub>
</div>

<br />

| 组件 | 推荐规格 / 实机配置 | 必需 | 说明 |
| :--- | :--- | :---: | :--- |
| **边缘主控板** | 地瓜机器人 **RDK X5**（8GB / 16GB，RDK OS / Ubuntu 22.04 ARM64） | ✅ | 10 TOPS BPU 跑 YOLO26m-Pose / V7.1-YOLO11m-BalCal (36类) / FaceID；CPU 跑 YAMNet 与 Web 服务 |
| **云台 IPC 摄像头** | 支持 **RTSP + ONVIF** 的家用云台球机（如 TP-LINK IPC44AN/54 等） | ✅ | 支持主/子双码流与 ONVIF 预设位云台防跟人跑偏（亦兼容 USB 摄像头） |
| **本地存储盘** | 1TB–2TB USB 3.0 移动硬盘（如 WD 2TB `ext4`，挂载 `/mnt/babycare-data`） | ⭐ 强烈推荐 | 存放事件无损 MP4、60s 静态抓拍与长期成长 SQLite/JSONL 档案 |
| **3.5 寸触控屏 &amp; 3D 打印支架** | Waveshare 3.5" SPI LCD (F) + 定制 **3D 打印桌面支架与镂空散热背板** | ⚪ 可选配件 | 40-pin 直插即用，零视频解码开销的床头状态/日志/快记看板 + 屏上离线配网（驱动见 [`third_party/rdk-lcd35f/`](./third_party/rdk-lcd35f/)） |
| **扩展预留接口** | 40-pin GPIO / I2C / USB / 标准事件总线 | 🔮 后续扩展 | 面向温湿度/环境传感器、多机位扩展与智能陪伴小车/机器人联动持续演进 |

---

## 🚀 5 分钟极速上手

### 第 1 步 · 克隆仓库
```bash
git clone https://github.com/xuguosheng110/babycare.git
cd babycare
```

### 第 2 步 · 一键安装（依赖 + BPU/声学模型 + 系统服务 + 离线自动配网）
```bash
# 标准部署（核心守护服务 + 离线自动热点配网）：
make install

# 含微雪 3.5 寸 SPI 触控屏的全家桶部署：
make install-all

# （可选）启用零 ROS2 的 DOSOD BPU 开放词汇道具识别（奶瓶/纸尿裤/安抚奶嘴）：
make install-dosod
```
> [!TIP]
> 想先预览将执行哪些操作而不改动系统？运行：`bash scripts/quickstart.sh --dry-run`

### 第 3 步 · 填入你的 IPC 摄像头 RTSP 并执行一键体检
```bash
# 1. 配置摄像头 RTSP（将 @IPC_USER@ / @IPC_PASS@ / @IPC_HOST@ 替换为你的摄像头信息）
sudo nano /etc/babycare/go2rtc.yaml
sudo systemctl restart babycare-go2rtc babycare-gate

# 2. 一键全链路健康体检（核验 BPU、磁盘、RTSP、YAMNet、全部服务并打印局域网访问地址）
babycare-doctor
```

看到全部 `[OK]` 后，在手机或电脑浏览器打开体检报告打印的局域网入口即可使用：
- **家长主站（推荐加入手机主屏幕）**：`http://<板卡IP>:8088/`
- **离线 Wi-Fi 配网页**：`http://<板卡IP>:8088/wifi`
- **3.5 寸床头状态看板**：`http://<板卡IP>:8088/kiosk`
- **运维与床位标定面板**：`http://<板卡IP>:8090/`

> 详细首次装机、硬盘格式化挂载、家庭人脸入库、云台防跑偏与飞书/DeepSeek 配置，请阅读 **[完整新手装机手册 `docs/QUICKSTART.md`](./docs/QUICKSTART.md)**。

---

## 📶 无网自动热点配网（零串口 · 搬家 / 月子中心即插即用）

断网或搬到月子中心/新家时，**无需接串口、无需插显示器**：

- **自动触发**：有网时热点静默不干扰 Wi-Fi；一旦同时无有线网且无可用 Wi-Fi 持续 **90 秒**，板卡自动拉起 WPA2 热点。
- **默认凭据**（随时可跑 `babycare-wifi guide` 或 `babycare-doctor` 查看）：
  - **热点名称**：`Babycare-Setup-<wlan0 MAC 后 4 位>`（如 `Babycare-Setup-7944`）
  - **默认密码**：`babycare88`（可在 `/etc/babycare/wifi-ap.json` 自定义）
  - **固定网址**：配网 `http://10.42.0.1:8088/wifi` ｜ 纯离线看护主站 `http://10.42.0.1:8088/`
- **防失联回退**：输错新 Wi-Fi 密码或超时会自动退回热点模式；带 3.5 寸屏时顶部自动亮出凭据条，直接在屏上点选连网。

<details>
<summary><b>🔧 展开查看：自定义热点配置 JSON 与常用运维命令（<code>Makefile</code>）</b></summary>

```bash
make help             # 查看所有快捷命令
make test             # 运行全部 Python 离线单元测试
make doctor           # 一键系统体检（BPU/温度/Wi-Fi/磁盘/RTSP/离线配网凭据）
make install          # 一键部署核心系统 + 无网自动配网
make install-all      # 一键部署核心系统 + 无网自动配网 + 3.5寸 SPI 触控屏
make install-dosod    # 下载官方 DOSOD-S RDK X5 BPU 模型（无 ROS2）并启用二轮复检道具感知
make wifi-guide       # 打印本机离线配网热点名称、密码与操作指引
make wifi-ap          # 手动立即开启离线配网热点
make lcd-status       # 检查 3.5寸 SPI 屏硬件（SPI/I2C5/GT911/systemd）
```

自定义 `/etc/babycare/wifi-ap.json` 示例（改完执行 `sudo systemctl restart babycare-wifi-ap`）：
```json
{
  "enabled": true,
  "iface": "wlan0",
  "ap_conn_name": "babycare-ap",
  "ap_ssid": "Babycare-Setup-7944",
  "ap_password": "your-8char-password",
  "ap_ip": "10.42.0.1",
  "offline_trigger_s": 90,
  "portal_port": 8088
}
```
</details>

---

## 🗺️ 演进蓝图：从单床守护到具身陪伴生态

| 阶段 | 里程碑主题 | 核心能力与演进方向 |
| :--- | :--- | :--- |
| **v2.0 – v2.1** `✅ 已落地` | **单场景边缘安全守护与成长底座** | • RDK X5 10 TOPS BPU+CPU 全栈局域网闭环、20–30fps 零转码直播与实时追踪<br />• 4 级 FaceID 家人陪护统计、纯 Python DOSOD 二轮高清道具复检 + 静物黑名单<br />• YAMNet 7 大声学场景 & 4 套影子哭声验证、事件无损录像 + 60s 定时抓拍<br />• 历史记录回溯中心（7/14/30 天周月趋势 + 全量回放）、DeepSeek Auto-Latest 复盘<br />• 3.5 寸 SPI 床头看板（独立驱动库）、无网 90s 自动配网、全自动化 GitHub CI |
| **v2.2** `🚧 规划中` | **分时段热力图与儿保随访档案** | • **24 小时分时段作息热力图**：直观呈现睡眠、清醒、喂奶、哭闹高发时段分布<br />• **周 / 月深度对比报告**：自动跟踪最长连睡爬坡、夜醒收敛、日均奶量与家人照护分工<br />• **可打印儿保随访档案包**：一键导出结构化周/月 PDF / Markdown / CSV 随访单 |
| **v2.3** `🧭 中期规划` | **精细情绪理解与月龄自适应陪伴** | • **哭声诱因与情绪轻量微调**：基于家长 8088 标注 + Pin 收藏的真实样本，本地增量微调（饿了/困了/尿湿/胀气/求抱）<br />• **月龄自适应节律模型**：覆盖 `0–3m（昼夜建立）→ 4–6m（翻身并觉）→ 7–12m（坐爬作息）` 动态抚养参考<br />• **高频照护动作端侧自识别**：姿态关键点 + DOSOD 道具 + 时序融合，持续提升本地闭环精度 |
| **v3.0** `🌌 长期愿景` | **多房间融合 × 具身智能陪伴生态** | • **多房间多机位协同融合**：婴儿房、卧室、客厅、游乐区多摄像头统一接入，跨房间拼接宝宝全天轨迹，消除盲区<br />• **智能陪伴小车 / 家庭机器人联动**：开放标准事件总线，融合“**固定机位全局守护 + 移动陪伴小车/机器人随行看护、语音安抚与互动记录**”<br />• **跨算力平台 & 100% 端侧大模型**：通过抽象 `backends/` 适配更多国产边缘算力板与 MiniPC（BPU / RKNN / ONNX / OpenVINO），结合本地小模型实现纯离线周/月成长总结 |

---

<details>
<summary><b>📂 展开查看：项目目录结构与可复用模块</b></summary>

```text
babycare/
├── babycare/                     # 核心边缘守护与 Web 服务（纯 Python stdlib + 轻量化 AI）
│   ├── portal_v2.py / .html      # 8088 家长主站（20fps 直播、历史回溯中心、周/月趋势、BPU遥测）
│   ├── kiosk.html                # 480x320 3.5寸床头状态/日志/硬件快查看板（零视频解码 + 软键盘配网）
│   ├── wifi_manager.py / .html   # NetworkManager 无网自动 AP 守护与安全回滚配网 (/wifi)
│   ├── doctor.py / sysmon.py     # 一键健康体检 CLI (babycare-doctor) + 硬件遥测与脱敏日志中心
│   ├── action_verify.py          # 三层细粒度动作识别与验证（本地多信号+DOSOD / 历史帧VLM / 1秒确认）
│   ├── analytics/                # 结构化事件日志 + 防抖会话归并 + 100%时间预算 + 多日趋势引擎
│   ├── audio/                    # L0 rFFT 能量门控 + YAMNet 521类 7大声景 + 4套哭声影子验证
│   ├── gate/                     # 视觉四层去误报感知、睡眠/门控 FSM、家人陪护追踪、真实空床统计
│   ├── plugins/faceid/           # 4级级联人脸检测 (YuNet) / 质检 / BPU 特征比对 / 投票插件
│   ├── plugins/dosod/            # 零 ROS2 开放词汇 DOSOD BPU 道具补充（运动突发 + 二轮高清复检 + 静物黑名单）
│   ├── cloud_ai/                 # 通用 OpenAI 兼容云 AI 客户端（DeepSeek Auto-Latest + 退役自愈 + 熔断）
│   ├── alerts/                   # 离线告警引擎与双通道飞书机器人（防刷屏告警 / 独立日报通道）
│   ├── backends/                 # 多板卡推理后端抽象层（RDK X5 BPU / ONNX / 扩展平台）
│   └── panel/                    # 8090 局域网运维与标定面板（人脸库、床位 ROI、场景切换、参数回滚）
├── third_party/rdk-lcd35f/       # 独立可复用第三方驱动库：RDK X5 微雪 3.5寸 ST7796S + GT911
├── accessories/spi_lcd35f/       # Babycare 可选 3.5寸 SPI 触控屏配件集成包（含悬浮返回胶囊）
├── deploy/                       # systemd 服务模板、go2rtc 模板、最小权限 sudoers 模板
├── scripts/quickstart.sh         # 一键装机脚本
├── docs/                         # 新手装机手册、视觉资产与历史验证档案
└── tests/                        # 全套自动化单元测试（GitHub Actions CI 持续验证）
```

</details>

---

## 🤝 参与贡献与开源协议

<div align="center">

欢迎提交 **Issue** 交流硬件适配与算法优化，或通过 **Pull Request** 共建模块（贡献规范见 [`CONTRIBUTING.md`](./CONTRIBUTING.md)）。

如果这个项目帮助到了你或启发了你的边缘 AI 实践，欢迎点一颗 ⭐ **Star** 支持持续迭代！

<sub>Released under the <a href="./LICENSE"><b>MIT License</b></a> · Built with care for every peaceful night.</sub>

</div>
