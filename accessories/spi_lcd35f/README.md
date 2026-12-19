# Babycare 配件模块：3.5 寸 SPI 触控屏看板（`accessories/spi_lcd35f/`）

本模块将通用第三方硬件驱动库 [`third_party/rdk-lcd35f/`](../../third_party/rdk-lcd35f/) 与 Babycare 专属 `480×320` 床头触控界面（`http://127.0.0.1:8088/kiosk`）解耦整合为**即插即用的可选配件方案**。

## 分层设计

| 层级 | 路径 | 职责 | 可复用范围 |
| --- | --- | --- | --- |
| **底层第三方驱动库** | [`third_party/rdk-lcd35f/`](../../third_party/rdk-lcd35f/) | ST7796S SPI 显示 + GT911 触控 C 源码、C 单测、systemd 单元、分辨率与 XFCE 调优脚本 | **跨项目通用**（任意 RDK X5 项目直接复用） |
| **Babycare 配件适配层** | `accessories/spi_lcd35f/`（本目录） | GTK3 + WebKit2 无边框 Kiosk 容器（`kiosk_app.py`）、桌面 1 键快捷方式、`babycare-kiosk.service` | **Babycare 可选配件**（随时启用/禁用） |

## 3.5 寸触控屏看板能力
1. **🏠 总览页**：`3 fps` 实时婴儿床缩略视频流（**轻点画面切换 `480×320` 全屏 `4 fps` 看护**）、一键锁机位/归位、今日睡眠/奶量/尿便/哭闹统计、CPU/BPU/温度/硬盘实时条；
2. **🍼 3 秒大按钮打点**：60/90/120ml 瓶喂、亲喂、尿湿、大便、私密 30 分钟、开心瞬间（支持 5 秒撤销）；
3. **🤖 动作验证**：待确认照护动作队列、一键触发脱敏 DeepSeek 视觉复核、1 秒确认并自动同步喂奶/换片记录；
4. **⚙️ 配置与硬件**：板卡温度、**BPU 算力与频率**、CPU、内存、Wi-Fi 带宽、2TB 硬盘余量，以及主题切换/静音 15 分/消警/7 项自检/云台控制。

## 触摸反馈

全屏看板通过 GTK 窗口角色启用 GT911 按下直传。按钮在按住时高亮，实际操作仍由原有的单次点击触发。切到桌面后，悬浮返回按钮和其他窗口沿用默认手势，`--windowed` 调试模式也保留默认行为。

更新时需要同时更新触控驱动和看板程序。旧驱动会忽略窗口角色。显示服务可在 X11 画面变化时提前唤醒，无需提高 SPI 时钟。可在看板按住底部导航键检查反馈，再切回桌面长按图标检查右键菜单。

## 一键部署与卸载

```bash
# 1. 安装底层驱动库 + Babycare 触控看板（自动调用 third_party/rdk-lcd35f）
sudo bash accessories/spi_lcd35f/install.sh

# 2. 若希望开机直接全屏进入 Babycare 触控看板：
sudo ENABLE_KIOSK=1 bash accessories/spi_lcd35f/install.sh

# 3. 仅停用 Babycare Kiosk（保留 SPI 桌面显示）：
sudo bash accessories/spi_lcd35f/uninstall.sh

# 4. 连同底层 SPI 驱动一并停用并关闭背光：
sudo bash accessories/spi_lcd35f/uninstall.sh --with-driver
```
