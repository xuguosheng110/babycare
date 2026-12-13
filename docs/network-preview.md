# D-20261010-01：开发执行、内网视频与跨网训练

D-20261010-04（当前）：用户已在公司明确恢复开发，现场确认为RDK X5＋EMEET PIXY USB＋既有专用2TB盘，PC为开发与Claude Code/GLM云交互入口。USB阶段优先，IPC/RTSP在USB验收后接入。每天18:00（Asia/Shanghai）由PC定时排入现有Codex聊天，推进一轮开发、一次批量代码提交与文档刷新并汇报；依赖PC与Codex在线。ChatGPT/Codex直接开发；旧两板Claude健康定时器不恢复，O6N历史与媒体不动。跟随与持续采集仅按现场证据验收，详见company-usb-handoff.md和daily-20261010.md（位于docs目录）。
> D-20261010-02：公司禁止隧道。以下Tailscale安装/跨网直连步骤已暂停，不执行。当前候选为公司批准的文件交换平台/对象存储白名单，或经允许的离线介质交换训练数据与模型；具体允许方式待确认。禁止用HTTPS封装隧道或远程命令轮询绕过约束，未授权不上传家庭媒体。


2026-10-10。ChatGPT/Codex直接开发、配置和验收；不再让Claude Code/GLM代写开发代码。现有Claude Code与GLM保留给后续长期维护验证及云端模型交互。用户已确认“CodeCoder”即Claude Code。独立采集不依赖云模型在线。

## 内网访问（已启动）

X5入口：`http://192.168.1.100:1984/`，用户babycare。随机密码只存X5 `/etc/babycare/preview.json`，本机0600副本 `~/.local/state/babycare-dev/20261010-access/preview-login.json`，不进入Git/飞书。

- IPC低清：`/stream.html?src=ipc_sub&mode=mse`，H.264 640×360＋AAC。
- USB：`/stream.html?src=usb_pixy&mode=mse`，H.264 1280×720，按需软件转码10fps，只是预览，不改变算法3–5fps设定；当前USB预览无音轨。
- IPC主码流：当前新建连接失败，直接FFprobe也返回Invalid data；不宣称已能预览。不重启既有录像以换取预览连接。

采用官方go2rtc v1.9.14/b5948cf ARM64二进制。服务babycare-preview与babycare-agent独立；API仅绑定X5局域网IPv4，启用账号认证（匿名401、认证200），转发RTSP仅127.0.0.1:8554，未开放公网映射。浏览器MSE经同一个HTTP端口播放，不依赖额外WebRTC端口；公司或外出接入需先加密组网，不将此HTTP端口直接暴露公网。凭据应只给可信管理者：原生go2rtc界面包含配置能力，不是多用户只读播放器。

独立验证：IPC低清/USB的HTTP MP4各取得16384字节及ftyp头，两路X5本地3秒完整解码exit0，未外发家庭媒体。未逐一验证手机浏览器；H.265主路有独立连接故障。回滚仅停止/禁用babycare-preview，不动babycare-agent。安装路径/opt/babycare-validation/go2rtc-1.9.14，配置/etc/babycare/go2rtc.yaml，日志journalctl -u babycare-preview（可能含私有源地址，分享前脱敏）。原生ffmpeg输入适配拒绝板端FFmpeg4.4，改用已支持的exec:ffmpeg推送路径，无需升级系统FFmpeg。

## EMEET内置跟随（命令已执行，效果未确认）

复用rm1138公开cam_ptz.sh原脚本，核对设备VID328f:PID00c0、/dev/hidraw0；执行track发32字节HID跟随设置与提交，不重写跟踪算法、不装自动隐私守护。UVC仅负责标准PTZ，自动跟随走厂商HID。

设备返回09 01 01 01…03及09 01 01 00…20，未匹配社区Go解析器期望的mode=01；因此仅证明命令写入和收到响应，不能宣称可靠回读“已开启”或实测追踪目标。pan/tilt当前0、zoom100，USB视频可解码；下一步对照实际有人移动的画面/云台状态验证。未发送privacy、音频降噪或固件命令。人脸跟随不代表宝宝身份；镜头运动/丢失目标仍unknown。

来源：[厂商](https://emeet.com/pages/emeet-pixy-support)、[HID脚本](https://gist.github.com/rm1138/ef132c3a39f3c1effabf6354e2eca965)、[社区HID解析](https://github.com/LarsArtmann/emeet-pixyd)。第三方源码仅存私有验证目录，未重新分发进本仓库。

## RTSP双层保留

目标：普通时段连续保留子码流；任一有效音频或视觉事件（运动、哭声等）保留主码流，覆盖事件前10秒至结束后10秒。重叠窗口合并；unknown、保护/收藏以及子路缺失时保留主路。前10秒依赖持续主路环形缓冲，主子流统一时基，处理晚到事件后才能作降级决定。

验证期仍全量保留主码流，已有素材不删。新增babycare.retention_tiers只计算非破坏性的保留建议；6项边界/保护测试通过，全仓236项234通过2跳过。事件索引、子路连续归档、缓冲晋升和自动降级尚未集成。USB为单输入，不假定存在设备原生双码流；另行扇出预览/检测。

## 公司算力与家庭网络

先按“家里X5采集与BPU实时推理，公司常开服务器做开发/训练”设计，具体公司台账条目/登录地址与安装组网客户端许可待确认。尚未向公司服务器传输任何家庭素材。

首选Tailscale：X5、公司服务器及查看设备分别加入私有网络，限制公司训练节点只访问X5的SSH/预览服务；不需要整段家庭子网路由。摄像头RTSP仍留家里，由X5中转。连接优先点对点，不能直连时走加密中继；实测带宽/丢包后决定直播或按任务拉取。依据[官方组网与子网路由说明](https://tailscale.com/docs/features/subnet-routers)。若公司政策不能使用托管协调服务，备选由公司管理的WireGuard节点/Headscale，需明确可达端点与防火墙授权。

训练使用私有标注清单、文件哈希、断点续传与限速，优先选定事件样本，不搬整日原片；结果产物记录权重/数据/代码版本，在X5影子回归后发布，保留回退。跨网断开只影响训练同步与远程查看，不影响家中采集/端侧推理。公司机器身份、GPU/磁盘和网络权限确认前不冒充已部署。
