# 同事安装（标准 RDK X5）

```bash
git clone <repo> && cd babycare
sudo ./install.sh --dry-run    # 先看将要做什么
sudo ./install.sh              # 安装；默认不启用摄像头/麦克风采集
```

装好后打开 `http://<板子IP>:8099/` 做误报/漏报标记与诊断包导出。

启用主采集（需已完成拍手校准并确认延迟参数）：

```bash
sudo ./install.sh --enable-capture
```

停主采集 / 卸载：

```bash
sudo systemctl disable --now babycare-go2rtc babycare-audio
sudo ./install.sh --uninstall   # 保留 /etc/babycare 与 /var/lib/babycare 与录像盘
```

不改动 cam-service、已有 portal、录像盘内容、babycare-daily.timer。

### Gate 输出

启用主采集后，门控片段写在录像盘 `/mnt/babycare-data/babycare/gate-clips/`（需已挂载）。
