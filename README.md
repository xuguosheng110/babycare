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
  <img src="https://img.shields.io/badge/Vision-Zero--ROS2%20DOSOD%20%2B%20YOLO-0284c7?style=flat-square" alt="Zero-ROS2 DOSOD" />
  <img src="https://img.shields.io/badge/Cloud%20AI-DeepSeek%20Auto--Latest%20(Optional)-7c3aed?style=flat-square" alt="DeepSeek Auto-Latest" />
</p>

<p>
  <a href="#-为什么选择-babycare">✨ 为什么选它</a> &nbsp;·&nbsp;
  <a href="#-边缘-ai-全栈算法引擎">🧠 AI 算法引擎</a> &nbsp;·&nbsp;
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

## 📊 RDK X5 实机实测表现（24/7 长期运行）

| ⚡ 原生直播延迟与帧率 | 🤖 整机 BPU 占用与温控 | 🔇 声学门控省电率 | 💾 2TB 硬盘写入策略 | 🔒 隐私与离线韧性 |
| :---: | :---: | :---: | :---: | :---: |
| **20–30 fps 零转码**<br /><sub>WebRTC / fMP4 直通 · 0% X5 转码</sub> | **~13% BPU · ~41°C**<br /><sub>YOLO + Pose + FaceID + 二轮 DOSOD</sub> | **跳过 75%–90% 推理**<br /><sub>L0 rFFT 自适应底噪 + 521 类 YAMNet</sub> | **事件无损 + 60s 抓拍**<br /><sub>动态/哭闹录 MP4 · 静态日均 ~38MB</sub> | **0 公网暴露**<br /><sub>断网 90s 自动拉起本地配网热点</sub> |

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

## 🧠 边缘 AI 全栈算法引擎

Babycare 采用 **“廉价门控前置 → 重模型按需唤醒 → 多帧时间窗防抖 → 语义归并成‘次’”** 的分层流水线，把 10 TOPS BPU 算力用在刀刃上：

| 模块 | 核心模型 / 算法 | 运行单元 | 触发策略 | 解决的实际痛点 |
| :--- | :--- | :---: | :--- | :--- |
| **原生满帧直播** | `go2rtc` WebRTC → fMP4 → MJPEG | 硬件零转码 | 按需透传 20–30fps | 手机毫秒级低延迟预览，不抢占板端 CPU/BPU |
| **视觉去误报感知** | `YOLO26M` + `YOLOv8s-Pose` + SORT 滑行 | **RDK X5 BPU** + CPU | 3 fps 常驻门控 | 17 点骨骼验真（兼容背身照护）+ 6h 静态椅物黑名单 + 4.5s 遮挡滑行防跳 0 + 夜视去噪 |
| **睡眠与门控 FSM** | 滞回滑窗门控 + 婴儿床 ROI 睡眠状态机 | CPU | 多帧时间窗 | 四重硬条件判入睡（静止 10m + 无哭声 + 有人 ≥80% + 在床 ROI ≥80%），空床 60s 强制退出 |
| **4 级家庭人脸** | `YuNet` 5 点对齐 + `faceID.hbm` | CPU + **X5 BPU** | 有人时 ≤1 fps | 自动识别爸妈/外婆/月嫂等 10 类角色，记录陪护时长与哭声响应秒数；大人离开即闭合会话 |
| **二轮复检道具感知** | 纯 Python **DOSOD**（零 ROS2，BPU ~30ms） | **RDK X5 BPU** | 有人 / 运动突发 / 哭声 | **Stage 1 全图宽召回(0.14) → Stage 2 局部裁剪放大高清复检(0.25)** + HOI 空间过滤 + 静态桌杯黑名单 |
| **多场景声学分析** | L0 rFFT 频带门控 + `YAMNet` (521 类) | CPU (TFLite) | 超过动态底噪唤醒 | 省 75%–90% 算力；同帧并行验证 **4 套哭声方案**（默认 `weighted_distress`）+ **7 大居家声景** |
| **云端复盘与复核** | **DeepSeek Auto-Latest**（默认 `deepseek-flash` → `V4.1-Flash-1214`） | 云端（完全可选） | 手动触发 / 每日定时 | 自动探测 `/v1/models` 追踪最新版 + 退役 404 自愈；历史复核自动抽当时录像/抓拍帧并强制人脸打码 |

### 全栈系统架构

```mermaid
flowchart TB
  subgraph SRC["📷 感知输入与持久化存储"]
    IPC["RTSP / ONVIF IPC 摄像头<br/>20-30fps 视频 + 16kHz 音频"]
    DISK["外接 2TB 录像数据盘<br/>/mnt/babycare-data (ext4)"]
  end

  subgraph EDGE["⚡ RDK X5 边缘计算层（10 TOPS BPU + 8核 ARM64）"]
    G2R["go2rtc 本地流枢纽<br/>RTSP :8554 · WebRTC :8555"]
    VIS["视觉与追踪流水线 (BPU)<br/>YOLO26M · YOLOv8s-Pose · 4.5s滑行<br/>4级 FaceID · 二轮高清 DOSOD + 静物黑名单"]
    AUD["声学多场景流水线 (CPU)<br/>L0 自适应底噪 rFFT · YAMNet 521类<br/>4方案哭声影子验证 · 7大居家声景"]
    FSM["高层状态机与语义归并<br/>Gate/Sleep FSM · 真实空床抱离 · 100%时间闭合<br/>事件无损 MP4 + 60s 静态抓拍"]
    DB["统一成长数据底座<br/>babycare.sqlite (WAL) + JSONL 日志"]
    AP["离线自动配网守护<br/>babycare-wifi-ap (无网 90s 自动开热点)"]
  end

  subgraph UX["📱 双端交互、运维与可选推送"]
    P8088["8088 家长主站（手机 / PC）<br/>20fps 直播 · 历史回溯中心 · 3秒打点<br/>周/月趋势 · AI复盘 · BPU遥测 · /wifi"]
    LCD["3.5寸 SPI 床头看板 (/kiosk)<br/>零视频解码 · 今日总览 · 守护动态/日志<br/>3秒大按钮快记 · 悬浮「返回看板」胶囊"]
    P8090["8090 标定与运维面板<br/>家庭人脸录入 · 婴儿床 ROI · 参数热回滚"]
    OUT["可选外发通道（默认关闭）<br/>飞书告警群 / 独立日报群 · DeepSeek Auto-Latest"]
  end

  IPC --> G2R
  G2R --> VIS --> FSM
  G2R --> AUD --> FSM
  FSM --> DB
  FSM --> DISK
  G2R ==>|"WebRTC / fMP4 满帧零转码直通"| P8088
  DB --> P8088
  DB --> LCD
  DB --> P8090
  DB -.->|"脱敏统计 / 本地人脸打码帧"| OUT
  AP -.-> P8088
  AP -.-> LCD
```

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
| **边缘主控板** | 地瓜机器人 **RDK X5**（8GB / 16GB，RDK OS / Ubuntu 22.04 ARM64） | ✅ | 10 TOPS BPU 跑 YOLO26M / Pose / FaceID / 二轮 DOSOD；CPU 跑 YAMNet 与 Web 服务 |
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
