# V-AGENT-20261007：设备服务与DSH首轮验证

> 历史报告：DSH部分已由2026-10-09 Claude Code迁移替代，DSH服务和运行时已卸载；当前入口见validation-claude-code.md。以下保留当时测试证据，不是现行安装指引。

决策D-20261007-02；日期2026-10-07（Asia/Shanghai）。这是一轮设备服务与运维Agent验证，不是24小时监护成品验收。

| 项目 | 实际证据 | 尚未证明 |
| --- | --- | --- |
| 守护单元/合成测试 | O6N最终全套37项通过（含9项Agent与1项DSH字段隔离），X5最终9项Agent检查通过 | 物理断电、真实磁盘热拔插、72小时覆盖 |
| O6N真实IPC | Agent连续进程有限运行15秒，产出约15.105秒H.265＋AAC，完整解码通过；随后用户systemd服务enabled/active、真实PTS心跳前进 | 音频内容有效性、昼夜、长期码率、事件识别 |
| O6N后台 | babycare-agent用户服务，linger已启用；媒体只写既有2TB盘，独立版本目录运行 | 桌面挂载路径冷启动稳定性仍未验收 |
| X5后台 | system级babycare-agent已enabled/active；等待状态waiting_disk／disk_uuid_not_bound | 10-07首轮只有系统卡；10-08新增专用2TB盘按用户授权格式化/绑定后已启动媒体录制，见validation-x5-storage.md |
| DSH运行时 | 官方@deepseek-ai/dsh 0.2.0-rc.2，Node 24.21.0 ARM64，两板已安装；Node下载校验官方SHA256 | DSH调用不代表产品算法或BPU能力 |
| 阿里API | 设备台账“阿里 API 1”现有Key，qwen-plus纯文本调用成功；DSH headless返回DSH_OK | GLM备用未测试，家庭媒体复核未测试 |
| DSH实际任务 | O6N在隔离源码副本上完成一次代码检查；两板生成脱敏运行状态结论 | 模型建议须人工/自动测试复核，未把错误建议直接改入代码 |
| DSH后台 | 两板babycare-dsh-ops.timer已启用，约每2小时生成一次本地运维结论；X5 systemd Result=success | DSH运维仅建议，不自动修生产系统或重启录像 |
| 数据边界 | 运维请求仅白名单状态字段；关闭DSH会话日志/遥测上传，运维profile禁用工具；密钥仅私有文件/进程环境 | 没有向API发送家庭媒体、摄像头口令、原始配置或私人标注 |

## 复现与位置

源码：babycare/agent.py、tests/test_agent.py、deploy/dsh_health.py。运行方法见device-agent.md。

O6N设备状态：~/.local/state/babycare-agent/status.json；DSH结论：~/.local/state/babycare-dsh/latest.json；软件与Node：~/.local/share/babycare-dsh-runtime；DSH私有配置：~/.config/babycare-dsh。原始stderr不写入公开报告。

X5安装：/opt/babycare/current（版本指针），设备配置/etc/babycare，状态/var/lib/babycare-agent；DSH /opt/babycare-dsh-runtime，私有配置/etc/babycare-dsh、状态/var/lib/babycare-dsh/reports/latest.json。只在系统卡安装软件/少量控制状态，未在系统卡存视频。实际连接信息留设备台账与私有配置。

连续会话位于数据盘continuous目录，状态为recording或stopped_unverified；只在完整验证后另行出具解码结果，不自动改为监护成功。新增连续CSV只读检查器并抽查三处真实音频输入，见validation-capture-audit.md；这不是有效覆盖率验收。一次性SQLite连续分段索引已完成825条独立验证及合成提交前/后进程中断恢复；15时已部署两板独立后台索引（见validation-capture-audit.md），跨会话运动±10秒、告警闭环、稳定冷启动挂载、每日分享渲染尚未完成；当前原片没有自动清理。

## DSH来源与限制

[官方CLI](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/cli/README.md)与[provider适配器](https://github.com/deepseek-ai/deepseek-harness/tree/master/packages/llm/llm-pi-ai)定义profile和兼容API。实际npm包随附README与配置dump用于核验本版字段。Node20下该版CLI使用import.meta.main而未正常启动；独立Node24运行时通过，不替换系统Node。

[阿里兼容API](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)用于文本连通检查。当前DSH框架来自DeepSeek，模型provider为阿里qwen-plus，二者分开配置。已有资料中的GLM可作为后续选项，无需再次索要Key。

2026-10-08用户授权的X5专用2TB盘已格式化为ext4并绑定，连续采集/索引已开始。初始waiting_disk记录保留为历史，当前盘与内容验证见[接盘实测](validation-x5-storage.md)。
