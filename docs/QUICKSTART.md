# Babycare 新手从零装机手册（RDK X5）

本手册面向首次拿到 RDK X5 开发板的新用户，按步骤操作约 **5–10 分钟**即可完成完整部署。

---

## 1. 环境准备

1. 为 RDK X5 烧录官方 **RDK OS（Ubuntu 22.04 aarch64）** 镜像并正常开机。
2. 确认板卡已连接局域网（有线 `eth0` 或 Wi-Fi `wlan0`）。
3. （推荐）将 1TB/2TB USB 3.0 外接硬盘格式化为 `ext4` 并持久化挂载到 `/mnt/babycare-data`：
   ```bash
   # 查看硬盘设备名（如 /dev/sda1）与 UUID
   lsblk -f

   # 首次使用可格式化为 ext4（请务必核对设备名，避免误格系统卡！）
   # sudo mkfs.ext4 -L babycare-data /dev/sda1

   sudo mkdir -p /mnt/babycare-data
   # 将下面 UUID 替换为 lsblk -f 输出的实际 UUID，写入 /etc/fstab：
   # UUID=你的UUID  /mnt/babycare-data  ext4  defaults,nofail,noatime  0  2
   sudo mount -a
   df -h /mnt/babycare-data
   ```

---

## 2. 一键安装 Babycare

```bash
git clone https://github.com/xuguosheng110/babycare.git
cd babycare

# 标准部署（核心服务 + 无网自动热点配网）
make install

# 如已安装微雪 3.5 寸 SPI 触控屏（ST7796S + GT911），改用：
# make install-all
```

脚本会自动完成：
- 安装 `ffmpeg`、Python 虚拟环境及依赖；
- 下载并校验 SHA256 哈希的感知与声学模型（YOLO / YAMNet 521 类）；
- 注册核心 `systemd` 服务与 `babycare-wifi-ap` 离线配网守护；
- 安装全局诊断命令 `babycare-doctor` 和 `babycare-wifi`。

---

## 3. 配置摄像头 RTSP（支持原生 20–30fps WebRTC 零转码）

1. 在你的家用摄像头 App（如 TP-LINK 物联 / 海康 / 萤石等）中开启 **RTSP / ONVIF**，记下局域网 IP、RTSP 账号与密码。
2. 编辑 `/etc/babycare/go2rtc.yaml`：
   ```bash
   sudo nano /etc/babycare/go2rtc.yaml
   ```
   将模板里的 `@IPC_USER@`、`@IPC_PASS@`、`@IPC_HOST@` 替换为你的摄像头信息（确保 `webrtc: listen: ":8555"` 已开启以获得原生满帧低延迟 WebRTC 直通）。
3. 重启流中继与核心引擎：
   ```bash
   sudo systemctl restart babycare-go2rtc babycare-gate babycare-continuous
   ```

---

## 4. 一键体检与打开网页

```bash
babycare-doctor
```

检查全部 `[OK]` 后，在同一局域网内的手机/电脑浏览器访问：
- **`http://<板卡IP>:8088/`**：查看原生满帧实时画面、AI 检测框、7 大声学场景、BPU/CPU/温度监控与每日成长统计；
- **`http://<板卡IP>:8090/`**：
  1. 在「**🛏 床位 ROI**」拖拽框选婴儿床区域；
  2. 在「**👥 家人管理 / 📸 实时采集**」录入爸爸、妈妈、外婆等家人人脸，自动统计床边陪护与哭声安抚响应；
  3. 在「**🎛 算法参数 → `cry`**」可一键切换 4 套哭声验证方案（带自动备份和回滚）。

---

## 5. 无网环境 / 搬到月子中心怎么办？（还没连上网时怎么进配网页）

> 安装 `--with-wifi-ap` 后，守护服务 `babycare-wifi-ap` 默认开机自启。**已联网时热点静默待命**；一旦无网线且无可用 Wi-Fi 持续 **90 秒**，板卡**自动拉起** WPA2 热点，无需串口或电脑。

1. **拔电带走**：将开发板、硬盘与摄像头带到新环境通电开机；
2. **等待自动拉起热点（约 90 秒）**：手机 Wi-Fi 列表会自动搜到 **`Babycare-Setup-<MAC后4位>`**（统一默认密码 **`babycare88`**；安装完运行 `babycare-doctor` 或 `babycare-wifi guide` 会直接打印本机热点名、密码与固定配网地址，建议首次装机时截图留存）；
3. **方式 A（无屏，手机配网）**：手机连上该热点 → 浏览器直接输入固定地址 **`http://10.42.0.1:8088/wifi`** → 选择月子中心 Wi-Fi 并输入密码连接（密码输错自动退回热点模式，不会失联；若现场完全没有路由器，连热点打开 `http://10.42.0.1:8088/` 也能直接离线看护）；
4. **方式 B（带 3.5 寸触控屏，最省心）**：断网开热点时屏幕顶部会自动亮出热点名与密码条，点它（或底栏 `⚙️ 配置/硬件 → 📶 Wi-Fi配网`）直接用屏幕软键盘连新 Wi-Fi，连手机都不用切；
5. **自定义热点名/密码/触发秒数**：编辑 `/etc/babycare/wifi-ap.json`（修改 `ap_ssid`、`ap_password` 或 `offline_trigger_s`）后执行 `sudo systemctl restart babycare-wifi-ap`；
6. **换环境后收尾**：若摄像头一并带到新环境，先让摄像头也连上同一 Wi-Fi，在 `8090` 或 `/etc/babycare/go2rtc.yaml` 更新一次 IPC 新 IP，并在 `8090 → 📍 场景切换` 新建 `maternity_center` 重画床位 ROI（满月回家一键切回 `home_bedroom`）。

---

## 6. 常见问题排查

| 现象 | 快速排查命令 |
| --- | --- |
| 整体状态不明确 | `babycare-doctor` |
| 网页看不到实时画面 | 检查 `/etc/babycare/go2rtc.yaml` 是否正确，再看 `journalctl -u babycare-go2rtc -n 30` |
| WebRTC 无法直连（如跨网段/严格防火墙） | 8088 网页会自动在 3 秒内降级到 **fMP4 原生满帧直通**（同样 0% 转码），无需手动干预 |
| 找不到板卡 IP / 没连上网 | 等待 90 秒连手机到 `Babycare-Setup-XXXX` 热点，或看 3.5 寸屏右上角实时 IP |
| 单独复用 3.5 寸屏驱动到其他项目 | 直接拷贝 [`third_party/rdk-lcd35f/`](../third_party/rdk-lcd35f/) 并执行 `sudo bash scripts/install.sh` |
