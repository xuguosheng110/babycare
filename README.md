<div align="center">

<img src="./docs/assets/hero-banner.jpg" alt="Babycare — Offline-First Edge AI Newborn Safety & Growth Companion" width="100%" />

<br />

<h1>🍼 Babycare</h1>

<p>
  <strong>100% 局域网私有化 · 边缘 AI 新生儿安全守护与数据驱动成长陪伴系统</strong><br />
  <sub>Offline-First Edge AI · Newborn Safety Guard, Heterogeneous BPU Perception &amp; Longitudinal Growth Companion</sub>
</p>

<p>
  <a href="https://github.com/xuguosheng110/babycare/releases/tag/v2.2.1"><img src="https://img.shields.io/badge/Release-v2.2.1-0ea5e9?style=flat-square" alt="Release v2.2.1" /></a>
  <a href="https://github.com/xuguosheng110/babycare/actions/workflows/test.yml"><img src="https://img.shields.io/github/actions/workflow/status/xuguosheng110/babycare/test.yml?branch=main&style=flat-square&logo=githubactions&logoColor=white&label=CI%20Tests" alt="Core Tests" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-0d9488?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Hardware-RDK%20X5%2010%20TOPS%20BPU-4f46e5?style=flat-square&logo=arm&logoColor=white" alt="RDK X5 BPU" />
  <img src="https://img.shields.io/badge/Privacy-100%25%20LAN%20Offline--First-059669?style=flat-square&logo=shield&logoColor=white" alt="100% LAN Offline" />
  <img src="https://img.shields.io/badge/Vision-YOLO26m--Pose%20%2B%20V8--YOLO11m--BalCal-0284c7?style=flat-square" alt="YOLO26m-Pose + V8-YOLO11m-BalCal" />
  <img src="https://img.shields.io/badge/Cloud%20AI-DeepSeek%20Auto--Latest%20(Optional)-7c3aed?style=flat-square" alt="DeepSeek Auto-Latest" />
</p>

<p>
  <a href="#-为什么选择-babycare">✨ 特性对比</a> &nbsp;·&nbsp;
  <a href="#-v220-三引擎边缘-ai-架构">🧠 AI 架构</a> &nbsp;·&nbsp;
  <a href="#-预编译模型下载百度网盘">📦 模型下载</a> &nbsp;·&nbsp;
  <a href="#-实机硬件与-3d-打印桌面套件">🧰 硬件套件</a> &nbsp;·&nbsp;
  <a href="#-5-分钟极速上手">🚀 5 分钟上手</a> &nbsp;·&nbsp;
  <a href="#-无网自动热点配网">📶 离线配网</a> &nbsp;·&nbsp;
  <a href="#-文档导航与历史研发子模块">📚 文档与日志</a> &nbsp;·&nbsp;
  <a href="#-演进蓝图">🗺️ 路线图</a>
</p>

</div>

---

> [!IMPORTANT]
> **安全与非医疗声明**：Babycare 面向家庭日常照护辅助、作息节律记录与成长趋势分析，**不构成医疗器械、医学诊断或窒息 / SIDS 防护承诺**；安全看护请始终以监护人现场照看为准。所有云端日报与多模态复核均默认关闭，启用后强制执行 **本地成人人脸高斯打码（Fail-Closed）+ 30 分钟私密时段硬跳过 + 日预算封顶熔断**。

---

## 📊 RDK X5 实机实测表现（`v2.2.0` 生产版 · 24/7 长期运行）

| ⚡ 原生直播延迟与帧率 | 🤖 整机 BPU 占用与温控 | 🍼 V8 母婴道具识别 (真机 BPU) | 🔇 声学门控省电率 | 💾 存储与离线韧性 |
| :---: | :---: | :---: | :---: | :---: |
| **20–30 fps 零转码**<br /><sub>WebRTC / fMP4 直通 · 0% X5 转码</sub> | **~20–24% BPU · ~41°C**<br /><sub>YOLO26m-Pose + V8-YOLO11m + FaceID</sub> | **40.0 ms · 48px+放大 98.2%**<br /><sub>5/5 国行贝亲 · 实拍白盖 S1 `0.650`</sub> | **跳过 75%–90% 推理**<br /><sub>L0 rFFT 动态底噪 + 521 类 YAMNet</sub> | **事件无损 + 60s 抓拍**<br /><sub>0 公网暴露 · 断网 90s 自动启热点</sub> |

---

## ✨ 为什么选择 Babycare？

围绕 **「守护宝宝安全的每一天，用连续沉淀的真实数据驱动科学监护、抚养与长期陪伴」** 从底层重新设计，告别商用监护器“云端付费 + 光影狂误报 + 看完即忘”的痛点：

| 维度 | 传统云端婴儿监护器 | 🍼 Babycare（`v2.2.0` 边缘 AI 私有底座） |
| :--- | :--- | :--- |
| **数据隐私** | 音视频上传厂商云端，按月付费 | **100% 局域网私有存储**（SQLite WAL + 外接 2TB 硬盘），断外网全功能照跑 |
| **抗误报能力** | 光影、空椅子、红外噪点疯狂报警 | **`YOLO26m-Pose` 骨骼验真**（空椅误报降 3×）+ 4.5s 追踪滑行 + 静物黑名单 + 声学动态底噪 |
| **声音理解** | 仅音量分贝告警，分不清哭声与杂音 | **YAMNet 521 类零额外算力** 同步追踪 **7 大居家/母婴声景** + **4 套哭声方案影子对比** |
| **细粒度照护** | 只看画面，不知道谁哄、喂了几次 | **4 级 FaceID 家人陪护统计** + **自训 36 类 BPU 道具与手腕放大复检** + 家长 1 秒幂等闭环 |
| **成长复盘** | 碎片通知，无法形成长期档案 | **24h 100% 时间闭合** + **历史任意日期回溯** + **7/14/30 天成长趋势** + **DeepSeek Auto-Latest** |
| **搬家与迁移** | 换 Wi-Fi / 去月子中心重绑困难 | **无网 90 秒自动拉起 WPA2 热点**，手机或 **3.5 寸床头触控屏** 零串口一键切换（支持 WPA3） |

```mermaid
flowchart LR
  L1["🛡️ L1 全天候安全守护<br/>20-30fps 零转码直播 · 实时追踪<br/>7大声景 · 云台防跑偏 · 分道防刷屏告警"]
  L2["📅 L2 分时段分析与日汇总<br/>24h 100%时间闭合 · 睡眠/夜醒归并<br/>奶量/尿便/哭闹/到场延迟 · AI复盘"]
  L3["📈 L3 周 / 月成长趋势洞察<br/>历史任意日期回溯 · 连睡爬坡曲线<br/>夜醒收敛 · 奶量节律 · 儿保随访档案"]
  L4["🤖 L4 科学抚养与具身陪伴<br/>月龄自适应模型 · 端侧动作微调<br/>多房间多机位融合 · 陪伴小车/机器人"]

  L1 --> L2 --> L3 --> L4
```

---

## 🧠 `v2.2.0` 三引擎边缘 AI 架构

采用 **“廉价门控前置 → 异构 3 引擎 BPU 协同（零 ROS2）→ 手腕关键点引导二轮高清放大 → 幂等语义归并”** 分层流水线，把 RDK X5 的 10 TOPS `bayes-e` BPU 算力用在刀刃上：

| 模块 | 当前主线模型 / 算法 (`v2.2.0`) | 运行单元 | 触发策略 | 核心能力 |
| :--- | :--- | :---: | :--- | :--- |
| **满帧原生直播** | `go2rtc` WebRTC → fMP4 → MJPEG | 硬件零转码 | 按需透传 20–30fps | 手机毫秒级低延迟预览，0% 抢占板端算力 |
| **引擎 1 · 人体与手腕** | **`YOLO26m-Pose`**（49.7ms）+ 二阶段追踪 | **RDK X5 BPU** | 3 fps 常驻门控 | 17 点骨骼验真、4.5s 遮挡滑行零 ID 切换，输出 `#9/#10` 手腕坐标驱动手持 HOI |
| **引擎 2 · 36 类母婴道具** | **`V8-YOLO11m-BalCal`**（40.0ms）+ `pose_wrist_zoom` | **RDK X5 BPU** | 有人 / 运动突发 / 哭声 | 18.9k 零泄漏数据 + 50% RGB/IR 均衡校准；手腕引导 220px 放大复检，极小奶瓶 98.2% 召回 |
| **引擎 3 · 家庭人脸** | `YuNet` 5 点对齐 + `faceID.hbm` | CPU + **X5 BPU** | 有人时 ≤1 fps | 识别爸妈/外婆/月嫂等 10 类角色，`person_id` 隔离与哭声响应延迟统计 |
| **声学与状态机** | L0 rFFT 底噪门控 + `YAMNet` + 滞回 FSM | CPU (TFLite) | 超底噪唤醒 | 7 大居家声景、4 套哭声影子对比、跨午夜睡眠拼接、停机自动闭合归 `offline_pct` |
| **动作闭环与复盘** | 幂等动作确认 + **DeepSeek Auto-Latest**（可选） | SQLite WAL + 云 | 1 秒确认 / 按需复核 | 同标签空间防抖、改类自动撤回、历史补录防误拦、人脸脱敏云复盘 |

```mermaid
flowchart TB
  subgraph SRC["📷 感知输入与本地存储"]
    IPC["RTSP / ONVIF 云台 IPC<br/>20-30fps 视频 + 16kHz 音频"]
    DISK["外接 2TB 硬盘 /mnt/babycare-data<br/>事件无损 MP4 + 60s 静态抓拍"]
  end

  subgraph BPU["⚡ RDK X5 10 TOPS BPU 异构三引擎流水线（零 ROS2）"]
    G2R["go2rtc 流枢纽<br/>RTSP :8554 · WebRTC :8555"]
    POSE["引擎 1 · YOLO26m-Pose (49.7ms)<br/>17点骨骼验真 · 4.5s追踪滑行<br/>输出照护者手腕坐标 #9/#10"]
    NUR["引擎 2 · V8-YOLO11m-BalCal (40.0ms)<br/>36类母婴+家居 · RGB/IR 均衡校准<br/>Stage-1 全图 + Stage-2 手腕 220px 放大"]
    HOI["手腕 HOI + 同标签空间连续防抖<br/>独立盲放大门限 + 6h 静物自学习黑名单"]
    FACE["引擎 3 · 4级 FaceID (YuNet + faceID.hbm)<br/>10类家人角色 · 陪护与到场延迟统计"]
  end

  subgraph CORE["🧠 声学 · 状态机 · 成长数据底座"]
    AUD["声学引擎 (CPU)<br/>L0 自适应底噪 -> YAMNet 521类<br/>7大声景 + 4套哭声影子验证"]
    FSM["Gate / Sleep / Action FSM<br/>停机自动闭合 · 跨午夜睡眠拼接<br/>严格 AWAKE 计醒 · 断流恢复续计"]
    VER["动作闭环 & SQLite WAL 底座<br/>幂等确认/撤回 · 历史补录 · 零截断时间线"]
    AP["离线自动配网 babycare-wifi-ap<br/>无网 90s 自动拉起 WPA2 热点"]
  end

  subgraph UX["📱 三端交互与可选通道"]
    P8088["8088 家长主站（手机 / PC）<br/>20fps 直播 · 历史回溯 · 3秒快记 · 周/月趋势"]
    LCD["3.5寸 SPI 床头看板 (/kiosk)<br/>零视频解码 · 总览/日志/快记 · 悬浮返回胶囊"]
    P8090["8090 标定与运维面板<br/>人脸库 · 婴儿床 ROI · 参数热回滚"]
    OUT["可选外发（默认关闭）<br/>飞书告警/日报双通道 · DeepSeek（人脸打码）"]
  end

  IPC --> G2R
  G2R --> POSE
  G2R --> AUD --> FSM
  POSE -->|"人物框 + 手腕坐标引导裁剪"| NUR --> HOI --> VER
  POSE --> FACE --> FSM
  POSE --> FSM --> VER
  FSM --> DISK
  G2R ==>|"WebRTC / fMP4 满帧零转码直通"| P8088
  VER --> P8088 & LCD & P8090
  VER -.->|"脱敏统计 / 人脸打码帧"| OUT
  AP -.-> P8088 & LCD
```

> [!TIP]
> **想知道完整演进与技术细节？** 包括 V3 → V8 迭代历程、RDK X5 实测 6 模型完整赛马表、为什么 GPU FP32 上 `YOLO26m` 更强但 INT8 BPU 主线选用 `V8-YOLO11m-BalCal`（量化误差实证）、为何停用旧版 `DOSOD` 及 18 项端侧加固清单，请参阅 **[`docs/BENCHMARKS_AND_EVOLUTION.md`](./docs/BENCHMARKS_AND_EVOLUTION.md)**。

---

## 📦 预编译模型下载（百度网盘 · 版本隔离）

为保持 Git 仓库轻量与开源合规，预编译 RDK X5 BPU `.bin`、6-head `.onnx`、PyTorch `.pt` 权重与 OpenExplorer `v1.2.8` 编译配置统一托管在 **百度网盘**（按版本号目录独立隔离，不含任何私有照片或敏感凭据）：

- **🔗 百度网盘公开下载目录（`babycare_release`，免提取码 / 永久有效）**：**<https://pan.baidu.com/s/5GCW0t0hullM4NdQcmhEXEQ>**

| 推荐版本（网盘目录） | 适用场景 | 大小 | 实机亮点 |
| :--- | :--- | :---: | :--- |
| 🏆 **`v8/01_RDK_X5_BPU_V8_YOLO11m_BalCal.zip`** | **v2.2.0 生产默认首选** | 17.7 MB | `40.0ms`，实拍白盖奶瓶 S1 `0.650`，57 款贝亲 48px+放大 `98.2%` (5/5 国行) |
| 🥈 `v8/04_RDK_X5_BPU_V8_YOLO26m_o2m_BalCal.zip` | 纸尿裤/奶嘴强化备选（一行切换） | 17.9 MB | `38.1ms`，纸尿裤 IR `60.2%`，安抚奶嘴 RGB `100%`，12 视频对照误报极低 |
| 📦 `v8/02_PyTorch...` & `03_ONNX...` / `V7.1` 归档 | 二次微调、跨平台移植与历史复现 | 35–240 MB | 含清洗/训练脚本、6-head FP32 ONNX 及 V7.1 / V6 历史归档 |

> 完整 64 位 SHA256 校验码与 1 分钟 RDK X5 部署命令见 **[`docs/BENCHMARKS_AND_EVOLUTION.md#6-百度网盘模型仓完整清单与-64-位-sha256-校验码`](./docs/BENCHMARKS_AND_EVOLUTION.md#6-百度网盘模型仓完整清单与-64-位-sha256-校验码)**；从零自训与编译流程见 **[`training/nursery_det/README.md`](./training/nursery_det/README.md)**。

---

## 📱 多端极简分工（细节看手机 · 夜间看床头屏）

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>🌐 家长主站 <code>:8088</code></h3>
      <ul>
        <li><b>满帧直通直播</b>：WebRTC / fMP4 零转码 + 追踪/人脸/BPU 道具框叠加</li>
        <li><b>历史回溯中心</b>：任意日期快选、事件无损 MP4、60s 抓拍与 24h 底片</li>
        <li><b>3 秒夜间快记</b>：喂奶 ml、尿湿/大便、30 分钟私密模式与 5 秒撤销</li>
        <li><b>周 / 月成长趋势</b>：7/14/30 天可视化趋势、CSV/MD 导出与 BPU 遥测</li>
      </ul>
    </td>
    <td width="33%" valign="top">
      <h3>📟 3.5 寸床头屏（22MB 原生引擎）</h3>
      <ul>
        <li><b>4.8ms 疾速触控</b>：25MHz 16-bit 2D 局部 SPI + 原生 Cairo 预缓存，按下即切零卡顿</li>
        <li><b>照护节律一目了然</b>：跨午夜距上次喂奶/换片计时、屏上 1 秒确认 AI 候选与 3 秒快记</li>
        <li><b>悬浮返回胶囊</b>：切桌面保留长按右键，角落常驻「<code>◀ 返回看板</code>」一点即回</li>
        <li><b>屏上离线配网</b>：顶栏网络胶囊直达 Wi-Fi 扫描与软键盘，底层驱动独立复用</li>
      </ul>
    </td>
    <td width="33%" valign="top">
      <h3>⚙️ 运维标定面板 <code>:8090</code></h3>
      <ul>
        <li><b>婴儿床 ROI 框选</b>：可视化鼠标拖拽标定睡眠监测区</li>
        <li><b>10 类家庭人脸库</b>：照片/实时抓拍入库，自动评估清晰度与偏航角</li>
        <li><b>参数热修改与回滚</b>：感知、声学、睡眠、道具、人脸配置一键回滚</li>
        <li><b>多场景档案切换</b>：家中 / 月子中心切换，MAC 寻址防 IPC 漂移</li>
      </ul>
    </td>
  </tr>
</table>

---

## 🧰 实机硬件与 3D 打印桌面套件

<div align="center">
  <img src="./docs/assets/hardware-setup.jpg" alt="Babycare Hardware Kit — Pan-Tilt IPC Camera, 3D-Printed babycare RDK X5 Stand with 3.5-inch Display, RDK X5 SBC & 2TB Storage" width="96%" />
  <br />
  <sub>实机开源套件一览：云台 IPC 摄像头 · 定制 3D 打印 <code>babycare ● RDK X5</code> 3.5 寸床头屏支架 · RDK X5 (10 TOPS BPU) &amp; 镂空散热背板 · 2TB 本地存储盘</sub>
</div>

<br />

| 组件 | 推荐规格 / 实机配置 | 必需 | 说明 |
| :--- | :--- | :---: | :--- |
| **边缘主控板** | 地瓜机器人 **RDK X5**（8GB / 16GB，RDK OS / Ubuntu 22.04 ARM64） | ✅ | 10 TOPS BPU 运行三引擎视觉流水线；CPU 运行 YAMNet 与 Web 服务 |
| **云台 IPC 摄像头** | 支持 **RTSP + ONVIF** 的家用云台球机（如 TP-LINK IPC44AN/54） | ✅ | 主/子双码流 + ONVIF 预设位防跟人跑偏（亦兼容 USB 摄像头） |
| **本地存储盘** | 1TB–2TB USB 3.0 移动硬盘（`ext4` 挂载 `/mnt/babycare-data`） | ⭐ 推荐 | 存放事件无损 MP4、60s 静态抓拍与长期成长 SQLite/JSONL 档案 |
| **3.5 寸触控屏 &amp; 支架** | Waveshare 3.5" SPI LCD (F) + 定制 **3D 打印支架与散热背板** | ⚪ 可选 | 40-pin 直插即用，零视频解码床头状态看板（驱动见 [`third_party/rdk-lcd35f/`](./third_party/rdk-lcd35f/)） |

---

## 🚀 5 分钟极速上手

```bash
# 1. 克隆仓库
git clone https://github.com/xuguosheng110/babycare.git
cd babycare

# 2. 一键安装核心服务 + 离线自动配网（带 3.5 寸 SPI 屏用 make install-all；先预览可跑 bash scripts/quickstart.sh --dry-run）
make install

# 3. 填入你的 IPC 摄像头 RTSP（替换 @IPC_USER@ / @IPC_PASS@ / @IPC_HOST@）并一键全链路体检
sudo nano /etc/babycare/go2rtc.yaml
sudo systemctl restart babycare-go2rtc babycare-gate
babycare-doctor
```

全部 `[OK]` 后，按体检输出访问局域网入口：家长主站 `http://<板卡IP>:8088/` ｜ 配网页 `/wifi` ｜ 床头屏 `/kiosk` ｜ 运维面板 `:8090/`。完整首次装机、V8 模型部署、硬盘挂载与人脸入库请看 **[`docs/QUICKSTART.md`](./docs/QUICKSTART.md)**。

---

## 📶 无网自动热点配网

断网或带到月子中心/新家时**无需串口与显示器**：连续无有线网且无可用 Wi-Fi **90 秒**后，板卡自动拉起 WPA2 热点：

- **热点名 / 默认密码**：`Babycare-Setup-<wlan0 MAC 后 4 位>` / `babycare88`（可在 `/etc/babycare/wifi-ap.json` 修改，随时运行 `babycare-wifi guide` 查看）
- **固定访问地址**：配网 `http://10.42.0.1:8088/wifi` ｜ 纯离线看护主站 `http://10.42.0.1:8088/`
- **防失联回退**：支持 WPA3-Personal (SAE) 与 IPv6 优先路由器，输错密码或超时自动退回热点模式

<details>
<summary><b>🔧 展开查看：常用 <code>Makefile</code> 运维命令与自定义热点 JSON</b></summary>

```bash
make help             # 查看全部快捷命令
make test             # 运行离线单元测试套件
make doctor           # 全链路体检（BPU/温度/Wi-Fi/磁盘/RTSP/配网凭据）
make install          # 部署核心系统 + 无网自动配网
make install-all      # 部署核心系统 + 无网自动配网 + 3.5 寸 SPI 触控屏
make wifi-guide       # 打印本机离线热点名称、密码与连接指引
make wifi-ap          # 手动立即开启离线配网热点
make lcd-status       # 检查 3.5 寸 SPI 屏硬件与服务状态
```

自定义 `/etc/babycare/wifi-ap.json`（改完执行 `sudo systemctl restart babycare-wifi-ap`）：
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

## 📚 文档导航与历史研发子模块

为保持首页简洁，所有历史版本变更、实验基准、训练流程与硬件驱动均按子模块独立归档，按需直达：

| 子模块 | 路径 | 收录内容 |
| :--- | :--- | :--- |
| **📜 版本发布日志** | **[`CHANGELOG.md`](./CHANGELOG.md)** | `v2.2.1` / `v2.2.0` / `v2.1.0` / `v1.x–v2.0` 完整语义化版本变更与里程碑记录 |
| **🔬 算法演进与真机基准** | **[`docs/BENCHMARKS_AND_EVOLUTION.md`](./docs/BENCHMARKS_AND_EVOLUTION.md)** | V3→V8 演进、6 模型 RDK X5 赛马、FP32 vs INT8 量化实证、18 项加固清单、V7.1/V8 完整 SHA256 |
| **📖 新手装机手册** | **[`docs/QUICKSTART.md`](./docs/QUICKSTART.md)** | 从烧录到上线：2TB 硬盘挂载、家庭人脸入库、云台防跑偏、飞书与 DeepSeek 配置 |
| **🏋️ 模型训练与 BPU 编译** | **[`training/nursery_det/README.md`](./training/nursery_det/README.md)** | 36 类数据清洗、Copy-Paste、6-head ONNX 导出、OE 1.2.8 均衡校准与 8-Gate 真机验收 |
| **📟 3.5 寸 SPI 屏生态** | **[`third_party/rdk-lcd35f/`](./third_party/rdk-lcd35f/README.md)** · **[`accessories/spi_lcd35f/`](./accessories/spi_lcd35f/README.md)** | 独立可复用 ST7796S + GT911 驱动库与 Babycare 床头看板配件包 |
| **🗂️ 产品架构与早期验证档案** | **[`docs/product-guide.md`](./docs/product-guide.md)** · **[`docs/portal-guide.md`](./docs/portal-guide.md)** · **[`docs/storage-policy.md`](./docs/storage-policy.md)** | 详细产品指南、8088/8090 说明、存储策略及早期阶段验证记录（`docs/validation-*.md`） |

<details>
<summary><b>📂 展开查看：代码仓库核心目录结构</b></summary>

```text
babycare/
├── babycare/                     # 核心边缘守护与 Web 服务
│   ├── portal_v2.py / .html      # 8088 家长主站（20fps 直播、历史回溯、周/月趋势、BPU 遥测）
│   ├── kiosk.html                # 3.5 寸床头状态/日志/快记看板（零视频解码 + 软键盘配网）
│   ├── wifi_manager.py / .html   # 无网 90s 自动 AP 守护与 WPA3/IPv4 安全配网 (/wifi)
│   ├── doctor.py / sysmon.py     # 一键健康体检 CLI + 硬件遥测与脱敏日志中心
│   ├── action_verify.py          # 细粒度动作候选融合、脱敏 VLM 复核与幂等 1 秒确认
│   ├── analytics/                # 结构化事件日志、防抖会话归并、100% 时间闭合与趋势引擎
│   ├── audio/                    # L0 rFFT 动态底噪 + YAMNet 521 类 7 大声景 + 4 方案影子哭声
│   ├── gate/                     # YOLO26m-Pose 追踪门控、睡眠 FSM、家人陪护与空床统计
│   ├── plugins/faceid/           # 4 级级联人脸识别（YuNet + faceID.hbm + 多帧投票）
│   ├── plugins/dosod/            # 零 ROS2 道具引擎（原生 6-head YOLO BPU 主线 + 兼容层）
│   ├── cloud_ai/                 # OpenAI 兼容云复盘（DeepSeek Auto-Latest + 退役自愈 + 熔断）
│   ├── alerts/                   # 离线告警引擎与告警/日报双飞书通道
│   ├── backends/                 # 多板卡推理后端抽象层（RDK X5 BPU / ONNX / 扩展平台）
│   └── panel/                    # 8090 局域网标定与运维面板
├── training/nursery_det/         # V3–V8 数据治理、训练、6-head 导出与 RDK X5 8-Gate 验收
├── third_party/rdk-lcd35f/       # 独立可复用 RDK X5 3.5 寸 SPI 触控屏驱动库
├── accessories/spi_lcd35f/       # Babycare SPI 床头看板与悬浮返回胶囊集成包
├── deploy/ & scripts/            # systemd 服务、go2rtc 模板与一键装机脚本
├── docs/                         # 装机手册、算法演进与真机评测档案、早期验证记录
├── CHANGELOG.md                  # 语义化版本变更日志
└── tests/                        # 自动化单元测试（GitHub Actions CI 持续验证）
```
</details>

---

## 🗺️ 演进蓝图

| 阶段 | 里程碑主题 | 核心能力与演进方向 |
| :--- | :--- | :--- |
| **v2.1 – v2.2** `✅ 已发布` | **三引擎 BPU 边缘安全守护与成长底座** | `YOLO26m-Pose` + `V8-YOLO11m-BalCal` + `FaceID` 异构三引擎、18 项端侧可靠性与防误报加固、历史回溯中心、7 大声景与 4 方案哭声、DeepSeek Auto-Latest、3.5 寸 SPI 屏与无网 90s 配网 |
| **v2.3** `🚧 下一步` | **分时段热力图与儿保随访档案** | 24 小时分时段作息热力图、周/月连睡爬坡与夜醒收敛对比报告、一键导出可打印儿保随访 PDF / Markdown / CSV 包 |
| **v2.4** `🧭 中期规划` | **精细情绪理解与月龄自适应陪伴** | 基于家长标注样本的哭声诱因本地轻量微调（饿/困/尿湿/胀气/求抱）、`0–3m → 4–6m → 7–12m` 月龄自适应抚养参考 |
| **v3.0** `🌌 长期愿景` | **多房间融合 × 具身智能陪伴生态** | 多房间多摄像头跨区轨迹拼接、开放标准事件总线联动智能陪伴小车/家庭机器人、跨国产算力平台（BPU/RKNN/ONNX）与端侧小模型 |

---

## 🤝 参与贡献与开源协议

<div align="center">

欢迎提交 **Issue** 交流硬件适配与算法优化，或通过 **Pull Request** 共建模块（规范见 [`CONTRIBUTING.md`](./CONTRIBUTING.md)）。<br />
如果这个项目帮助到了你，欢迎点一颗 ⭐ **Star** 支持持续迭代！

<sub>Released under the <a href="./LICENSE"><b>MIT License</b></a> · Built with care for every peaceful night.</sub>

</div>
