# V-CLAUDE-20261009：执行框架替换与独立验收

D-20261009-01，用户明确要求卸载两板DSH，改为Claude Code执行，Codex对齐任务并验收；任务、步骤、结果和验收先保存本地Markdown，飞书按日／阶段同步。

## 已完成实机证据

- O6N与X5的babycare-dsh-ops.timer已stop/disable，service已停止；删除专用运行时、独立Node、profiles／配置、工作副本及服务单元。daemon-reload后两板timer均LoadState=not-found、ActiveState=inactive。只保留私有历史最后结论和卸载清单，不保留可执行DSH。
- 两板安装官方npm包@anthropic-ai/claude-code-linux-arm64 2.1.293的原生ARM64程序；下载包SHA512与注册表integrity一致，两板二进制SHA256相同。
- 复用设备台账现有阿里按量API Key，迁移到~/.config/babycare-claude/provider.json（0600），未在任务文本／代码／报告输出Key。没有换成Coding Plan订阅Key。
- 实际端点https://dashscope.aliyuncs.com/apps/anthropic，模型qwen3.8-max；阿里官方当前选型页将其列为高能力／最强推理选项。该具体Key的直接API请求与两板Claude Code CLI均成功，modelUsage实际为qwen3.8-max；没有自动回退小模型。
- O6N无工具CLI返回BABYCARE_CLAUDE_OK；X5返回X5_CLAUDE_OK，is_error=false。O6N实际Read＋Edit工具读入合成挑战文件并创建完全一致的OUTPUT.md；不只是文本API冒烟。
- 迁移前后O6N采集PID671073、X5采集PID17934保持不变，NRestarts=0；两端采集／索引心跳继续更新。未重新格式化／重挂数据盘或重启录像。
- babycare每2小时自动化已更新为Claude Code执行、Codex验收；保持每天20时汇总与日／阶段批量PR，不新建重复PR，不自动合并。

## 版本与来源

二进制SHA256：`a43629e888f0a7d96c5e8de62abf44852433a7ff2481574688db3e5b6399491f`。

[Claude Code官方设置](https://code.claude.com/docs/en/setup)、[阿里Claude Code接入](https://help.aliyun.com/zh/model-studio/claude-code)、[阿里模型选型](https://help.aliyun.com/zh/model-studio/text-generation-model)。官方install.sh在当前网络返回403，因此改用官方npm发布的ARM64包并校验integrity；不是安装第三方仿制客户端。

Claude Code显示的成本／上下文元数据对第三方模型不具权威性，费用以阿里账单为准。当前只验证文本与文件工具，不代表家庭音视频云复核、事件算法或全天监护验收。

## 执行与验收状态

第一次以restricted模式发起的开发任务只暴露Read工具，不能写文件，已终止；改用仅Read／Edit工具与acceptEdits在独立源码副本中执行，未开放shell、网络、生产配置或媒体访问。此失败保留，不能声称第一次任务完成。

Claude Code已实际实现deploy/claude_health.py、17项测试及配置／单元样例；Codex独立审查并运行专项17项通过、全仓110项108通过2跳过（27.743秒）。执行者RESULT误写20项，按实际发现的17项记录。部署另由Claude Code通过单条已审查、固定源码哈希的Bash命令完成；两端新babycare-claude-health.service返回generated，model_names=[qwen3.8-max]，timer为enabled／active，每2小时出具建议。运维报告只读白名单状态且无工具，不执行生产修改。O6N与X5报告位于各自~/.local/state/babycare-claude/reports/latest.json。

采集与索引保持原服务，PID与NRestarts未变。新健康服务回退只需停用babycare-claude-health.timer／service；不恢复已卸载DSH，不触碰媒体、磁盘、采集或索引。

开发任务先后出现只读工具配置、回复引用了错误任务内容，以及大任务长时间无代码产出的失败，均未计为成功；改用实际具名Markdown和限定工具，独立比对工作单与diff后才验收。额外shell预检命令被限定命令权限拒绝；补充对已审查脚本的Read权限后，实际批准的部署命令执行成功。此轮证明有界代码任务与受控部署，不等于无限制自主运维已验收。

EMEET PIXY任务未交付适配代码，保留未完成状态；下一轮拆分身份探测、协议收发与跟随回读任务，不重复超大任务。

USB设备确认为EMEET PIXY（VID328f:PID00c0）；当前HID访问权限不足，设备台账现有O6N账号的本机SSH认证未成功。尚未发送跟随命令，宝宝目标选择、双人／遮挡／暗光及镜头移动保护均未实机验收。

## 已验收源码指纹

- deploy/claude_health.py：`f87203850f861d223ecc0cb51c5d4983bb77ee1aaa0852669ae0cf1e78508120`。
- tests/test_claude_health.py：`78346e37e2c94fc66159dc7e2230abd0b4b959a5f0cc80289750f63d038f4cff`。
- deploy/claude_launcher.py：`f4ac09a6700159ed16530785cbdd966985694f562282766d487d6ac6d6715154`。

飞书正文已同步此次执行决策；总方案与原需求仍分别使用既有文档。Git代码本地累计，等待日／阶段批量更新运行时PR #4；没有新建或合并PR。
