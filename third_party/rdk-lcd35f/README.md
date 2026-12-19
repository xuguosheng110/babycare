# `rdk-lcd35f` — Waveshare 3.5inch RPi LCD (F) 第三方驱动库（RDK X5）

独立、零业务依赖的 **RDK X5 + 微雪 Waveshare 3.5inch RPi LCD (F)** 用户态驱动库，包含：
- **ST7796S SPI `480×320` 桌面镜像驱动**（`src/rdk-lcd35f.c`）：通过 `libgpiod` + `/dev/spidev1.1` + `XDamage/XFixes/pixman` 增量行刷新，保留鼠标指针，不占用 `/dev/fb0`；未接 HDMI/DSI 时自动设 `:0` 桌面为 `480×320`，接外屏时按比例缩放不改外屏分辨率。
- **GT911 I2C5 五点电容触控驱动**（`src/rdk-touch35f.c`）：读取 `/dev/i2c-5` 地址 `0x5d`，通过 `uinput` 注入五点直触事件，支持防抖、长按 1 秒合成右键、拖动互斥与多指透传。
- **离线 C 单元测试**（`tests/test-touch.c`）：管道仿真验证坐标映射、黑边裁剪、双击、长按互斥、防抖、拖动、五指与异常包。
- **全套运维与配置脚本**（`scripts/`）：一键编译安装、卸载、状态自检、分辨率切换、XFCE 触控体验调优/还原。

## 目录结构

```text
third_party/rdk-lcd35f/
├── VERSION                         # 库版本号 (1.0.0)
├── Makefile                        # 支持 make / make check / make install / make uninstall / make clean
├── README.md                       # 本说明文档
├── src/
│   ├── rdk-lcd35f.c                # ST7796S SPI 480x320 X11 镜像守护进程
│   └── rdk-touch35f.c              # GT911 I2C5 五点电容触控守护进程
├── tests/
│   └── test-touch.c                # GT911 解析与手势仿真 C 单元测试
├── systemd/
│   ├── rdk-lcd35f.service          # 显示守护单元
│   └── rdk-touch35f.service        # 触控守护单元
├── config/
│   └── rdk-lcd35f.env.example      # /etc/default/rdk-lcd35f 运行参数模板
└── scripts/
    ├── install.sh                  # 一键编译、单测、安装到 /opt/rdk-lcd35f 并启用服务
    ├── uninstall.sh                # 停止/禁用服务（--purge 彻底清理文件）
    ├── status.sh                   # 一键检测 SPI/I2C5/uinput/X11/systemd 状态
    ├── rdk-screen35f               # 无头桌面分辨率切换（auto/native/wide/original）
    └── xfce-touch-tune.sh          # XFCE 单点打开/双击阈值/480x320 字号一键调优或还原
```

## 快速复用（任意 RDK X5 项目）

将本目录拷贝到目标 RDK X5（或作为 Git submodule / `third_party/` 引入），执行：

```bash
# 1. 一键编译、跑 C 单元测试、安装到 /opt/rdk-lcd35f 并启用自启服务
sudo bash third_party/rdk-lcd35f/scripts/install.sh

# 如需同时应用 XFCE 3.5寸触控字号与单点打开优化：
sudo APPLY_XFCE_TUNE=1 bash third_party/rdk-lcd35f/scripts/install.sh

# 2. 一键检查硬件与服务状态
rdk-lcd35f-status
```

## 日常运维命令

```bash
# 查看状态与日志
rdk-lcd35f-status
journalctl -u rdk-lcd35f -u rdk-touch35f -b -n 20 --no-pager

# 强制刷新 / 重启 / 停用（关闭背光）/ 恢复
sudo systemctl reload rdk-lcd35f
sudo systemctl restart rdk-lcd35f rdk-touch35f
sudo systemctl disable --now rdk-lcd35f rdk-touch35f
sudo systemctl enable --now rdk-lcd35f rdk-touch35f

# 临时切换桌面分辨率（当某桌面弹窗大于 480x320 时）
sudo -u sunrise DISPLAY=:0 rdk-screen35f wide      # 切到 720x480
sudo -u sunrise DISPLAY=:0 rdk-screen35f native    # 切回原生 480x320

# 一键应用或还原 XFCE 触控优化
bash /opt/rdk-lcd35f/xfce-touch-tune.sh --apply
bash /opt/rdk-lcd35f/xfce-touch-tune.sh --restore

# 卸载驱动（可选 --purge 清理 /opt/rdk-lcd35f）
sudo bash third_party/rdk-lcd35f/scripts/uninstall.sh
```

## 可选运行参数（`/etc/default/rdk-lcd35f`）

可复制 `config/rdk-lcd35f.env.example` 到 `/etc/default/rdk-lcd35f` 按需覆写：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `LCD_DESKTOP` | `480x320` | 无外屏时自动设置的 X11 分辨率（`480x320` / `720x480` / `1024x768` / `keep`） |
| `LCD_MADCTL` | `0x28` | ST7796S 屏幕方向寄存器；画面上下颠倒时改为 `0xe8` |
| `LCD_HZ` | `12000000` | SPI 时钟频率（Hz）；长杜邦线干扰时可降至 `8000000` |
| `TOUCH_HOLD_MS` | `1000` | 长按右键时间（500–3000 ms）；设为 `0` 切回原生触摸 |
| `TOUCH_SLOP_PX` | `8` | 单指防抖像素容差（2–16 px） |
| `TOUCH_FLIP_X` / `TOUCH_FLIP_Y` | `0` / `1` | 横屏轴翻转开关（`0` 或 `1`） |

## 让指定窗口在按下时响应

GTK3 应用可以在显示主窗口之前调用 `win.set_role('rdk-touch-direct')`。驱动在首个单指触点检查该位置命中的 X11 窗口及其父窗口，精确匹配 `WM_WINDOW_ROLE`。命中后立即上报按下，直到全部抬手才结束这次手势。应用负责处理自己的长按。窗口标题、焦点和被遮挡的窗口不会触发这个模式。

默认桌面仍保留长按右键。触控空闲时每轮等待 `5 ms`，原生触摸期间等待 `3.5 ms`。显示服务默认启用 **25 MHz 16-bit SPI 像素传输**、**2D 紧包围盒局部刷新（优先推送底部 `y=260..320` 触控区）**、**480×320 1:1 零 pixman 直转**与 **`XDamage` 空闲零等待唤醒**（连续刷屏最短间隔 `LCD_MIN_MS=15 ms`，空闲检查约 `100 ms`，安装脚本同步写入 `/etc/tmpfiles.d/rdk-lcd35f-debug.conf` 静音 `spidev` 内核调试刷屏）。如遇旧线材花屏，可在 `/etc/default/rdk-lcd35f` 回退 `LCD_HZ=12000000`、`LCD_WORD_BITS=8`。

可在本目录运行以下测试。第一条只用管道模拟输入，第二条需要 Xvfb 和 xauth，在虚拟桌面验证窗口嵌套、遮挡与隐藏。两条都不向实际桌面注入触摸。

```sh
make check
xvfb-run -a -s "-screen 0 480x320x24 -nolisten tcp" env TEST_TOUCH_X11=1 ./build/test-touch
```

## 硬件排针接线参考

按微雪 3.5inch RPi LCD (F) 标准 40-pin 排针直插 RDK X5：
- **SPI 显示**：物理脚 12（背光）、13（复位）、15（DC 命令/数据）、19（MOSI）、23（SCLK）、24（CE1 → `/dev/spidev1.1`）
- **I2C 触控**：物理脚 3、5 对应 I2C5（`/dev/i2c-5`，GT911 地址 `0x5d`）
- 更改接线前请务必先关机断电。

## 上游参考
- [Waveshare 3.5inch RPi LCD (F) User Guide](https://docs.waveshare.net/3.5inch_RPi_LCD_F/User-Guide-Raspberry-Pi/)
- [D-Robotics RDK X5 SPI Display Pin Mapping](https://d-robotics.github.io/rdk-course-demos/beginner/x5/spi-display/)
