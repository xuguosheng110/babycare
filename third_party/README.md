# Babycare 第三方库与硬件驱动库（`third_party/`）

本目录用于存放**独立封装、与 Babycare 业务逻辑完全解耦的第三方库 / 硬件驱动库**，支持在任意 RDK X5 项目或其他机器人/比赛项目中直接整体拷贝复用。

## 库清单

| 目录 | 版本 | 硬件 / 领域 | 说明 | 接入位置 |
| --- | --- | --- | --- | --- |
| [`rdk-lcd35f/`](./rdk-lcd35f/) | `1.0.0` | RDK X5 + 微雪 Waveshare 3.5inch RPi LCD (F)（ST7796S SPI `480×320` + GT911 I2C5 五点电容触控） | 独立 C 语言驱动库 + C 单元测试 + `systemd` 守护单元 + 分辨率切换 / XFCE 触控调优 / 硬件自检 / 一键安装卸载脚本 | [`accessories/spi_lcd35f/`](../accessories/spi_lcd35f/) |

## 复用约定
1. **零业务耦合**：`third_party/` 下任何库都不包含 Babycare 业务 URL、数据库路径或配置；
2. **源码原样保留**：上游 C 源码置于 `src/`、`tests/`，通过 `Makefile` 参数（如 `-Isrc`）构建，不侵入修改驱动核心逻辑；
3. **跨项目一键部署**：在其他 RDK X5 板卡上只需拷贝对应目录并执行 `sudo bash scripts/install.sh` 即可完成编译、单测、安装与服务托管。
