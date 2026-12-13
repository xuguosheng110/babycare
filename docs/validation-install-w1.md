# W1 install.sh 验收（公司板 babycare-company，2026-10-21）

源码：PC `dev/v1-w1` @ `40fa0ed`（及本验收补丁）同步到 `/opt/babycare/dev/w1` 后执行 `./install.sh`（**无** `--enable-capture`）。

## 安装前

| 项 | 状态 |
|---|---|
| cam-service / portal | active / active |
| babycare-feedback / go2rtc / audio | 无单元 / inactive / inactive |
| `/etc/babycare/go2rtc.yaml` | 已存在（自定义，sha 已记录） |
| 录像盘 `/mnt/babycare-data/babycare` | 164990498368 bytes |

## 安装结果

脚本 EXIT=0。apt 新装 python3-scipy 等；YAMNet / go2rtc 已存在且 sha256 校验通过；保留已有 `go2rtc.yaml`；创建用户 `babycare`、`/opt/babycare/{app,venv}`、`cry.json`、`install-flags.json`。

## 验收表

| 检查 | 结果 |
|---|---|
| `babycare-feedback` | **enabled + active**（:8099） |
| `babycare-go2rtc` / `babycare-audio` | **disabled + inactive** |
| babycare-gate 单元 | 不存在（本版 install 未安装 gate 服务，符合预期） |
| cam-service / portal | 仍 **active** |
| `/dev/video0` | 空闲（主采集未抢占） |
| `go2rtc.yaml` sha | 与安装前一致 |
| 录像盘目录字节数 | 与安装前一致（未写入） |
| YAMNet sha256 | `10c95ea3…317de` |
| go2rtc v1.9.14 sha256 | `359fabad…04b50` |
| cry 默认 | threshold 0.1，k=2，n=3 |
| install-flags | `enable_capture: false` |
| 反馈页冒烟 | 标记误报 → FP=1；报告漏报 → missed=1；诊断包 200，默认无 clips/；LAN `http://192.168.1.100:8099/` → 200 |
| PYTHONPATH=/opt/babycare/app | venv 可 import；cry 默认 0.1/2/3 |

## 安装中发现并已修

1. `/etc/babycare` 原为 `0700`，服务用户无法读 `cry.json` → install 改为 `0750 root:babycare`；机密文件保持 `0600` 在诊断包中记为 `<unreadable>`。
2. `diag_bundle` 遇权限错误会拖垮导出 → 跳过不可读文件。
3. 自检 import 补 `PYTHONPATH=$APP`；非 git 目录可用 `BABYCARE_GIT_REV` 写入 `installed-git.txt`。

## 回滚（验收成功，保留安装；需要时）

```bash
# 只停反馈页
sudo systemctl disable --now babycare-feedback

# 全卸载（保留 /etc/babycare、/var/lib/babycare、录像盘）
sudo /opt/babycare/dev/w1/install.sh --uninstall

# 主采集本就未启用；若曾误开：
sudo systemctl disable --now babycare-go2rtc babycare-audio
```

快照目录：`/root/.local/state/w1-install-20261021/`。
