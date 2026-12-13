# 设备 Agent 安装与运行

当前是采集守护服务首版，Claude Code负责另一路受控开发/运维，Codex独立验收。服务显示capturing_unverified只代表FFmpeg时间戳在前进；不等于声音完整、宝宝事件识别或24小时产品验收。

## 配置与命令

复制configs/agent.example.json并填写capture_config、state_dir、retry_seconds、modules。capture_config沿用RTSP/USB配置字段，必须绑定storage_uuid才能启动；密钥通过本地凭据文件注入。state_dir仅保存少量状态与轮转日志，可在系统盘；媒体只写配置的数据盘。modules当前只接受capture或空列表，不识别模块报错。

```bash
python3 -m babycare.agent --config /etc/babycare/agent.json
# 有限时长验证
python3 -m babycare.agent --config /etc/babycare/agent.json --max-seconds 15
```

参考deploy/babycare-agent.service.example，填入实际解释器、安装目录、配置和服务用户。系统服务使用multi-user.target；用户服务使用default.target并确认linger。systemd负责退出重启与整个进程组回收；SIGTERM会请求FFmpeg完成当前分段。安装前备份旧版本，升级到独立版本目录再切换，回滚同理，不在正在采集的运行目录直接改代码。

## 状态与存储

状态位于state_dir/status.json，变化日志health.jsonl最多约1MiB后轮转一份；通过updated_at判断心跳新鲜程度。starting、waiting_disk、waiting_configuration_or_storage、connecting、capturing_unverified、degraded、disabled、stopped分别展示，不能把systemd active当作监护正常。

连续数据位于storage_root/continuous/device_id/session_id，短MP4分段＋FFmpeg segments.csv＋session.json。该目录与M0 runs分开；已由独立后台模块建立SQLite元数据索引，跨会话运动归档和自动清理尚未实现。意外中断的recording会话重启后标interrupted_unverified，不能伪造结束时间或成功；完整解码和引用对账仍需后台校验模块。

设备UUID未配置、缺盘、错盘、空间低于保留水位均不启动媒体写入。运行时磁盘异常会停止FFmpeg并重试，恢复已绑定盘后重新采集；缺失期间记录状态变化。进程不可捕获的断电需下次启动与独立观察端发现，当前不是双机自动故障接管。

## 操作与当前边界

- 停止：systemctl [--user] stop babycare-agent；启动/重启同理。
- 检查：systemctl [--user] is-active babycare-agent，再检查status.json及媒体校验，不能只看active。
- X5接盘：2026-10-08用户明确授权新增东芝2TB USB专用盘使用前格式化，已完成ext4、UUID绑定和/mnt/babycare-data挂载，媒体位于其babycare子目录。只对已核验的新增盘执行本次授权，后续接回直接按UUID挂载；不重复格式化或默认处理其他陌生盘。
- 摄像头IP、账号、密码、RTSP路径按README私有配置更新；错误日志不包含认证URL。
- 连续元数据索引已由独立服务部署；算法事件、通知、72小时覆盖、冷启动挂载验收和每日剪辑仍待完成，未由本服务代替。

## Claude Code执行层

D-20261009-01替换DSH：两板已卸载旧运行时／独立Node／配置及定时服务，安装Claude Code 2.1.293，现有阿里Key与qwen3.8-max的两板CLI实测通过。新健康脚本17项专项检查通过，两板定时器已启用并真实返回generated，不能继续使用旧DSH服务命令。

具体开发／操作由Claude Code按限定工作单执行，Codex独立验收；本地Markdown保存任务、步骤、结果、失败和回退，飞书按日／阶段同步。私有启动器、目录和受限任务命令见[agent-handoff.md](agent-handoff.md)，当前实测见[validation-claude-code.md](validation-claude-code.md)。云任务与采集服务完全分开，不能自行重启录像或改生产版本。

## 独立后台媒体索引

两板已部署babycare-index.service＋babycare-index.timer，独立于采集release；每次结束后约60秒再次执行。O6N索引真实连续会话，X5已绑定新增专用2TB ext4盘并开始索引；不在系统卡创建媒体数据库。数据库位于storage_root/index/media.sqlite3，状态在O6N ~/.local/state/babycare-index/status.json、X5 /var/lib/babycare-index/status.json。

每轮最多4个会话，按持久cursor轮转；最多发现4096项，超限报错；单会话CSV仍限16MiB。40秒轮间预算与systemd 50秒硬超时限制单次执行，Nice=10、IO idle。单会话失败继续其他会话，状态记degraded；掉盘整体停止本轮。不读媒体内容或发网络请求，不控制录像/事件/清理。旧DSH运维已卸载；新Claude健康入口读取采集守护白名单状态；索引健康需单独读取上述status和systemd结果，尚未加入新健康入口。

indexed_unverified只表示本轮检查的元数据及文件stat通过，剩余会话数在remaining_sessions_in_cycle；不是整体健康或已解码覆盖。新轮先写starting，异常中断不能留下新的成功心跳；结合updated_at和systemd Result识别卡住/超时。文件缺失/变化、CSV截断、空列表均不得被报告为有效监护。

O6N启停/查询（X5使用系统级systemctl，去掉--user）：

```bash
systemctl --user status babycare-index.timer babycare-index.service
systemctl --user disable --now babycare-index.timer
systemctl --user stop babycare-index.service
```

回滚时只停止索引timer/service，保留数据库与状态，不删除WAL/SHM、不回退schema、不重启babycare-agent。软件保存在独立版本目录：O6N ~/.local/share/babycare-index/releases/20261008-worker-v1；X5 /opt/babycare-index/releases/20261008-worker-v1。unit模板在deploy/babycare-index.*.example；后续更新须新目录与检查后再切换ExecStart/WorkingDirectory。当前版本只有schema1，陌生库拒绝迁移。
