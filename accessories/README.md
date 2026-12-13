# Babycare 可选硬件配件模块（`accessories/`）

本目录用于存放**与 Babycare 核心守护服务完全解耦的可选硬件配件方案**。核心系统（`go2rtc` / `audio` / `gate` / `continuous` / `portal :8088` / `panel :8090` / `alerts`）无需任何配件即可独立运行；插入可选配件后按对应子目录 `install.sh` 一键启用即可。

底层跨项目通用的硬件驱动源码与脚本统一沉淀在 [`third_party/`](../third_party/)，配件层只保留 Babycare 专属交互与集成编排，方便你在其他 RDK X5 项目或比赛中直接复用驱动库。

## 已支持配件清单

| 配件模块 | 依赖第三方库 | 硬件规格 | 核心能力 | 状态 |
| --- | --- | --- | --- | --- |
| [`spi_lcd35f/`](./spi_lcd35f/) | [`third_party/rdk-lcd35f/`](../third_party/rdk-lcd35f/) | 微雪 Waveshare 3.5inch RPi LCD (F) · ST7796S SPI `480×320` + GT911 五点电容触控 | 零延迟 X11 镜像 + 专属 `480×320` 床头触控看板（`http://127.0.0.1:8088/kiosk`）：实时视频流与轻点全屏看护、3 秒大按钮打点、动作验证、云台归位/静音/自检与 CPU/BPU 硬件监控 | ✅ 已实机集成 |

## 配件接入约定
1. **驱动与业务分离**：底层驱动以独立第三方库维护在 `third_party/`，零 Babycare 耦合；
2. **零侵入通信**：配件不直接读写 SQLite 或 `/etc/babycare/*.json`，统一通过本机 `http://127.0.0.1:8088` API 通信；
3. **随时可拔插/关闭**：禁用配件 systemd 服务即可瞬间回到无屏模式，不影响录像、AI 推理与飞书推卡；
4. **跨板一键复原**：换新 RDK X5 时，执行对应配件的 `install.sh` 即可完整复原驱动、单测、校准和触控界面。
