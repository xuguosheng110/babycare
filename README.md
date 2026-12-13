# Babycare — 局域网私有化新生儿边缘看护与成长分析系统

[![Core Tests](https://github.com/xuguosheng110/babycare/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/xuguosheng110/babycare/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0d9488.svg)](./LICENSE)
[![Platform](https://img.shields.io/badge/Platform-RDK%20X5%20ARM64-4f46e5.svg)](#硬件清单)
[![Python](https://img.shields.io/badge/Python-3.10%2B-0284c7.svg)](#5-分钟快速上手)

**Babycare** 是一套专为 **地瓜机器人 RDK X5** 打造的 **100% 局域网离线优先、零公网端口暴露** 的新生儿智能看护与成长记录系统。单块开发板即可并行完成：

- **⚡ 原生满帧零转码实时看护（WebRTC + fMP4 直通）**：通过 `go2rtc` 直接透传摄像头原生 H.264 码流（与 RTSP 源 20/30fps 同步、端到端 <200ms、板端 0% 转码 CPU），前端零开销 SVG 叠加人体框 / 人脸身份 / 床位 ROI。
- **🧠 BPU + CPU 异构多模态感知**：
  - **视觉（10 TOPS BPU）**：YOLO 人体/关键点 + 婴儿床 ROI 睡眠状态机 + **4 级级联 FaceID**（家人自动识别陪护时长与哭声响应延迟）+ ONVIF 云台防跟人跑偏守护。
  - **声学（YAMNet 521 类 · 零额外算力）**：L0 自适应底噪门控省电 + **4 套哭声识别方案同帧影子对比** + **7 大母婴与居家声学场景**（哭闹/呜咽、婴儿笑声/咿呀学语、人声陪护/叹气、咳嗽/喷嚏/拍嗝、开关门/敲门、水流/白噪音、烟感/火警）。
- **💾 零漏检 24/7 无损连续底片 + 事件剪辑**：主码流 `-c:v copy` 无损 10 分钟分段循环写入 2TB 外接盘（滚动保留 14 天）+ 事件剪辑保留 60 天 + 人工标注片段永久防删 Pin。
- **📶 离线自动热点配网 & 换环境无缝迁移**：无网 90 秒自动拉起 `Babycare-Setup-XXXX` 局域网热点，手机连热点既可配置新 Wi-Fi 也可离线看护；支持「家中 ↔ 月子中心」一键切换 ROI 场景；密码错误自动回退热点不失联。
- **📱 极简双端交互 + 可选 3.5 寸 SPI 触控屏配件**：手机/PC 打开 `:8088` 3 秒记录喂奶/尿便、查 7 天睡眠与奶量趋势、导出儿保随访 CSV/MD、查板卡温度/CPU/BPU/硬盘与脱敏开发者日志；插上微雪 3.5 寸 SPI 屏即可变身床头触控看板（底层驱动独立封装于 [`third_party/rdk-lcd35f/`](./third_party/rdk-lcd35f/)）。

> **安全与非医疗声明**：本项目仅供家庭日常照护与成长记录辅助，**不构成医疗器械、医疗诊断或窒息/SIDS 防护承诺**；看护请始终以监护人现场照看为准。所有云端日报/视觉复核均默认关闭且支持私密时段硬跳过与本地人脸自动打码。

---

## 系统架构

```mermaid
flowchart LR
  subgraph Input["感知与输入层"]
    IPC["RTSP IPC 摄像头\n主码流 4K/20fps · 子码流 H.264/20fps"]
    DISK["2TB 外接录像盘\n/mnt/babycare-data"]
  end

  subgraph Edge["RDK X5 边缘计算层（10 TOPS BPU + 8核 ARM64）"]
    G2R["go2rtc 本地流中继\nRTSP :8554 · WebRTC :8555"]
    CONT["24/7 无损连续录像\n-c:v copy · 10min分段"]
    GATE["babycare-gate 核心引擎\nBPU YOLO + 4级FaceID + 睡眠FSM\nYAMNet 7大声学场景 & 4方案影子验证"]
    DB["统一数据存储\nbabycare.sqlite + JSONL"]
    WIFI["babycare-wifi-ap\n无网 90s 自动拉起配网热点"]
  end

  subgraph UI["局域网交互与配件层"]
    P8088["8088 家长主站\nWebRTC 满帧 · 3秒打点 · BPU监控 · /wifi配网"]
    P8090["8090 管理面板\n人脸入库 · 床位ROI · 场景切换 · 参数回滚"]
    LCD["可选配件：3.5寸 SPI 触控屏\nthird_party/rdk-lcd35f + /kiosk"]
    BOT["可选飞书群机器人\n哭声/断流告警 + 绿色恢复卡 + 晚间日报"]
  end

  IPC --> G2R
  G2R --> CONT --> DISK
  G2R --> GATE --> DB
  G2R -->|"WebRTC/fMP4 零转码直通"| P8088
  DB --> P8088
  DB --> P8090
  P8088 --> LCD
  DB --> BOT
  WIFI -.-> P8088
```

---

## 硬件清单

| 组件 | 推荐规格 | 是否必需 | 说明 |
| --- | --- | --- | --- |
| **边缘主控板** | 地瓜机器人 **RDK X5**（8GB / 16GB，RDK OS / Ubuntu 22.04 aarch64） | 必需 | 10 TOPS BPU 跑视觉检测与人脸识别，CPU 跑 YAMNet 声学分析 |
| **摄像头** | 支持标准 **RTSP + ONVIF** 的家用 IPC（如 TP-LINK IPC44AN/54 等） | 必需 | 建议主码流录底片、子码流 H.264 做实时预览与检测（亦兼容 USB 摄像头） |
| **存储盘** | 1TB–2TB USB 3.0 移动硬盘（`ext4`，挂载到 `/mnt/babycare-data`） | 强烈推荐 | 支撑 14 天 24/7 无损底片 + 60 天事件剪辑 |
| **3.5 寸触控屏** | 微雪 Waveshare 3.5inch RPi LCD (F)（ST7796S SPI + GT911 I2C 触控） | 可选配件 | 直插 40-pin 排针，支持离线屏上配网、全屏实时看护与一键打点 |

---

## 5 分钟快速上手

### 第 1 步：克隆仓库
```bash
git clone https://github.com/xuguosheng110/babycare.git
cd babycare
```

### 第 2 步：一键安装（自动安装依赖、模型、服务与离线自动配网）
```bash
# 仅安装核心守护服务 + 无网自动热点配网（推荐标准部署）：
make install

# 如果已插上微雪 3.5 寸 SPI 触控屏，直接全家桶一键安装：
make install-all
```
> 想先预览会执行哪些操作而不改动系统？运行：`bash scripts/quickstart.sh --dry-run`

### 第 3 步：填入你的摄像头 RTSP 并运行一键体检
```bash
# 1. 编辑摄像头流地址（将 @IPC_USER@ / @IPC_PASS@ / @IPC_HOST@ 替换为你的摄像头信息）
sudo nano /etc/babycare/go2rtc.yaml
sudo systemctl restart babycare-go2rtc babycare-gate babycare-continuous

# 2. 一键系统体检（检查 BPU、磁盘、RTSP、YAMNet、全部服务并打印局域网访问地址）
babycare-doctor
```

看到全部 `[OK]` 后，用手机或电脑浏览器打开体检报告打印的局域网地址即可使用：
- **家长日常看护主站**：`http://<板卡IP>:8088/`
- **离线 Wi-Fi 配网页**：`http://<板卡IP>:8088/wifi`
- **3.5 寸触控屏看板**：`http://<板卡IP>:8088/kiosk`
- **高级运维与算法面板**：`http://<板卡IP>:8090/`

更详细的首次装机、硬盘格式化挂载、人脸入库、云台防跑偏与飞书告警配置，请查阅 **[完整新手装机手册 `docs/QUICKSTART.md`](./docs/QUICKSTART.md)**。

---

## 无网自动配网（零串口 / 换环境即插即用）

> **核心疑问：还没连上网、进不去网页时，怎么知道热点名和密码？怎么操作？**

- **自动触发状态**：安装 `--with-wifi-ap` 后，守护服务 `babycare-wifi-ap` 开机常驻。**已联网时热点静默待命**（不干扰家庭 Wi-Fi）；一旦同时无有线网且无可用 Wi-Fi 持续 **90 秒**，板卡**自动拉起**本地 WPA2 热点。
- **默认统一凭据（随时可用命令行 `babycare-doctor` 或 `babycare-wifi guide` 查到）**：
  - **热点名称（SSID）**：`Babycare-Setup-<板卡 wlan0 MAC 后 4 位>`（如 `Babycare-Setup-7944`，手机 Wi-Fi 列表直接搜 `Babycare-Setup-`）
  - **默认 WPA2 密码**：`babycare88`
  - **固定配网网址**：`http://10.42.0.1:8088/wifi`（不依赖外网和路由器；纯离线看护主站为 `http://10.42.0.1:8088/`）

### 两种配网方式（按是否有屏二选一）

1. **无屏模式（搬到月子中心 / 新家 / 开源新用户）**：
   1. 开发板通电开机，等待约 **90 秒**，手机 Wi-Fi 列表会出现 `Babycare-Setup-XXXX`；
   2. 手机连接该热点，输入默认密码 `babycare88`（或你提前改过的密码）；
   3. 手机浏览器输入固定地址 **`http://10.42.0.1:8088/wifi`** → 点选新环境 Wi-Fi → 输入密码连接；
   4. **防失联保护**：若密码输错或超时，板卡自动退回热点模式；若现场完全没有路由器，手机连热点打开 `http://10.42.0.1:8088/` 也能直接离线看护与打点。
2. **带 3.5 寸 SPI 触控屏模式（最省心，连手机都不用切）**：
   - 断网自动开热点时，3.5 寸屏顶部会**自动亮出橙色提示条**直接显示热点名、密码与 `10.42.0.1:8088/wifi`；
   - 点击提示条（或底栏 `⚙️ 配置/硬件 → 📶 Wi-Fi配网`），可直接在屏上扫描周边 Wi-Fi 并用屏幕软键盘输密码直连。

### 自定义热点名称 / 密码 / 触发秒数

编辑 `/etc/babycare/wifi-ap.json`（密码至少 8 位）并重启守护服务：

```bash
# 随时打印本机真实热点名、密码、固定配网地址与操作步骤
babycare-wifi guide
# 或运行综合体检（底部也会一并展示离线配网凭据）
babycare-doctor

# 自定义热点名、密码或自动触发秒数（默认 90 秒）
sudo nano /etc/babycare/wifi-ap.json
```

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

```bash
sudo systemctl restart babycare-wifi-ap
```

> **搬家 / 月子中心小提示**：若摄像头（IPC）一并带去新环境，连上新 Wi-Fi 后摄像头 IP 会变化，只需在 `8090` 面板或 `/etc/babycare/go2rtc.yaml` 更新一次 IPC 地址即可。

---

## 常用命令速查（`Makefile`）

```bash
make help             # 查看所有快捷命令
make test             # 运行全部 Python 离线单元测试
make doctor           # 一键系统健康体检（含 BPU/温度/Wi-Fi/磁盘/RTSP/离线配网凭据）
make install          # 一键部署核心系统 + 无网自动配网
make install-all      # 一键部署核心系统 + 无网自动配网 + 3.5寸 SPI 屏
make install-lcd      # 单独安装/重装 3.5寸 SPI 触控屏配件
make wifi-guide       # 打印离线配网热点名称、密码、触发规则与换环境操作指引
make wifi-status      # 查看当前 Wi-Fi / 热点 JSON 状态
make wifi-ap          # 手动立即开启离线配网热点
make lcd-status       # 检查 3.5寸 SPI 屏硬件（SPI/I2C5/GT911/systemd）
```

---

## 目录结构与模块复用

```text
babycare/
├── babycare/                     # 核心边缘守护与 Web 服务（零重框架，纯 stdlib + 轻量化 AI）
│   ├── live_stream.py            # 按需低延迟 MJPEG 兼容广播枢纽
│   ├── portal_v2.py / .html      # 8088 家长主站（WebRTC/fMP4 直通、AI框、BPU监控、开发者日志）
│   ├── kiosk.html                # 480x320 3.5寸触控屏界面（含全屏看护与触控配网键盘）
│   ├── wifi_manager.py           # NetworkManager 无网自动 AP 守护与安全回滚配网
│   ├── wifi_portal.html          # 手机端离线配网界面 (/wifi)
│   ├── doctor.py                 # 一键健康体检 CLI (babycare-doctor)
│   ├── sysmon.py                 # RDK X5 CPU/BPU/温度/内存/带宽/磁盘/脱敏 journald 日志
│   ├── continuous_recorder.py    # 24/7 无损连续底片录制 (-c:v copy)
│   ├── action_verify.py          # 三层细粒度动作识别与验证（喂奶/换片/抱哄）
│   ├── audio/                    # YAMNet 521类 7大声学场景 + 4套哭声影子验证 + L0能量门控
│   ├── gate/                     # 视觉感知、睡眠状态机、家人陪护追踪与 SQLite 引擎
│   ├── plugins/faceid/           # 4级级联人脸检测/质检/识别/投票插件
│   ├── alerts/                   # 离线告警引擎与飞书群机器人推卡（含断流自动恢复卡）
│   └── panel/                    # 8090 运维面板（人脸采集、床位 ROI、场景切换、参数回滚）
├── third_party/
│   └── rdk-lcd35f/               # 独立可复用第三方驱动库：RDK X5 微雪 3.5寸 ST7796S + GT911
├── accessories/
│   └── spi_lcd35f/               # Babycare 可选 3.5寸 SPI 触控屏配件集成包
├── deploy/                       # systemd 服务模板、go2rtc 模板、sudoers 最小权限模板
├── scripts/quickstart.sh         # 一键装机脚本
├── docs/                         # 新手装机手册、架构设计与历史验证归档
└── tests/                        # 540+ 项自动化单元测试（GitHub Actions CI）
```

---

## 参与贡献与开源协议

- 欢迎提交 Issue 与 Pull Request，规范见 [`CONTRIBUTING.md`](./CONTRIBUTING.md)。
- 详细新手装机手册与算法设计文档保存在 [`docs/`](./docs/) 目录（推荐从 [`docs/QUICKSTART.md`](./docs/QUICKSTART.md) 开始）。
- 本项目基于 **[MIT License](./LICENSE)** 开源。
