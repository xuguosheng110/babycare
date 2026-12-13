# V-PRESENCE-20261009：三态时序证据门控

当前范围：实验时序门控＋13时新增到达新鲜度包装层，均未接生产。17时补充最新帧队列丢帧不能桥接确认时长的联动检查，见[输入队列验证](validation-frame-queue.md)；未因此完成真实时钟/周期poll接入。原门控对应05:01北京时间自动任务，实际执行/采集状态检查在07:07–07:13；不是宝宝检测器或已上线的离开事件。基线47a6a834b6d51182b248fe313ae9e7332afd1cb4；任务BC-PRESENCE-20261009-0500。

## 范围与行为

Claude Code 2.1.293／阿里qwen3.8-max在隔离目录实现experiments/presence_gate.py，Codex另写独立验收测试并运行两板。版本presence-gate-experimental-v0.1，无模型、权重或神经网络调用；规则作为推理后时序编排在CPU执行，不改变最终CIX NPU/X5 BPU模型路线。

输入由上游提供源时间、present/absent/unknown、画面健康、镜头稳定、ROI有效，以及宝宝身份或充分离开证据。质量标志必须是明确布尔True，数字1、字符串、缺省值都不算证据；通用person框不自动确认宝宝，没有检测框也不自动确认离开。

- 在场连续2秒、离开连续10秒，默认允许相邻时间差最多0.5秒，以源时间累计，适用3/5fps实验；初值来自既有方案，未经宝宝真值标定。
- 任一unknown、镜头移动、无效ROI/身份、相反观察或超过间隔立即打断连续证据；重复/倒退/非有限时间拒绝并清空状态。
- evidence_since_s记录当前连续证据起点，confirmed_at_s记录首次达到确认阈值的输入时刻。它们不是已经存入事件库的离开起止；尚未实现跨缺失区间的partial事件。
- 所有结果固定production_enabled=false、recording_action=keep，无停止录像、发送通知、写索引或删除素材入口。实验内部absent对应已累计证据状态，不能直接当产品absent_confirmed事件。

## 输入、版本与可复核结果

输入全为确定性合成时间序列；家庭媒体、框、私人标注未读取或上传。代码及测试SHA256：

- presence_gate.py：78eefd48c84d19e51fd2a84c820f362e7b1b607300616e079aa67793efad6ab1
- test_presence_gate.py：ac9fc0f4c023be7e6ee8fa718285e415d33a6a677966a91bf2dc4ff835416b05（同时固定合成用例定义）

两板六份被测源码/测试逐字节hash一致，完整列表及聚合见experiments/public-presence-results.json。运行命令为隔离目录内python3 -m unittest discover -s tests -v，仅包含本轮19项与既有哭声融合14项/视觉质量4项，不是全仓测试。

| 检查 | 实际结果 | 限制 |
| --- | --- | --- |
| O6N合成契约 | 37/37通过，0.006秒；其中新增19项 | 计时是测试套件耗时，不是推理时延 |
| X5同源码合成契约 | 37/37通过，0.071秒；其中新增19项 | 没有新增BPU模型推理 |
| 3/5fps时间网格 | 各在2.0秒确认在场、10.0秒确认离开；证据起点0 | 只是给定布尔证据的规则检查 |
| 通用person/未检出框 | 两帧率下分别持续3/11秒仍0次确认 | 不能估计实际漏检/误检率 |
| 缺失与边界 | 镜头移动/遮挡/ROI无效、标签相反、间断、时间倒退、非法配置均不延续确认 | 上游健康/身份/离开证据产生器未实现 |
| 哭声回归 | 原18项通过；强音频独立、缺相机/ROI不得提供视觉支持 | 未重跑真实音频/图像模型 |

X5验证目录/opt/babycare-validation/presence-gate-20261009-0500，仅有实验源码和合成测试；O6N工作单/RESULT/REPAIR/ACCEPTANCE、日志与前后状态在~/.local/state/babycare-claude/tasks/20261009-0500-presence-gate。

## 失败、修复与验收边界

首次实现17项测试中16项通过，非法构造参数一项的24个子例因异常类型TypeError与验收API约定ValueError不符而失败；按独立修复工作单统一。审查同时发现时间倒退诊断先清空旧时间导致显示None，以及极小正阈值可能被浮点容差单帧确认，已由Claude Code修复并新增两项回归后全部通过。初始失败日志保留，没有修改测试去掩盖失败。Claude Code仅Read/Edit工具，未声称自己执行测试；发布由Codex验收决定，本次未发布生产版本。

基础门控仍只在update收到输入时重新计算。13时新增FreshPresenceGate包装层可由周期poll检查到达新鲜度，超时返回unknown，详见下文；没有安装后台调度，调用方仍须持续poll，不能缓存最后一次absent来控制录像。真实掉帧监视、队列年龄及单调时钟/媒体PTS映射仍待集成。

## 同轮设备核验

07:10与07:12两次只读检查：O6N采集PID671073、X5 PID17934均active/NRestarts0、前后不变；采集与索引updated_at均前进，分别capturing_unverified和indexed_unverified。monitoring_validated=false，事件启用false。X5专用盘仍挂载ext4；剩余O6N约1843.08GiB，X5约1828.33GiB，未格式化/重挂/重启录像。

Claude健康最新结论为06:44/06:45北京时间generated，实际模型qwen3.8-max、advisory_only=true、automatic_actions=false；内容只说明心跳和能力限制，与直接状态一致。状态前进不等于媒体内容全覆盖、宝宝安全或72小时有效监护。

## 下一步与归档

先实现可审计的ROI/宝宝身份/充分离开证据接入及事件区间/缺失边界，再以冻结宝宝场景标注做影子评估，最后验证返回缓存和空场策略。现有CIX驱动、X5预编译模型溯源及EMEET HID权限限制无新证据，不重复空测；哭声漏检、手口/喂养/玩耍继续按algorithm-readiness.md逐项推进。

代码在本地累计等待算法PR #3日批。2026-10-09 09时阶段汇总已将本完整报告并入总方案下既有算法子文档XuS5drMOPoaIJZxjjCXc5ygwngd（revision30），总方案正文/入口revision251已回读；GitHub尚未同步，不建新PR、不自动合并。


## 2026-10-09 13时：输入停止时的状态新鲜度

任务BC-PRESENCE-FRESHNESS-20261009-1305，基线7a421b15e0602d6a8de31faa9495d8aab4b19d81。继11时手部硬件兼容检查后，本轮推进P0持续运行需要的算法输入停顿保护，未再次重复公开静态图或无变化的CIX驱动阻塞。原基础门控不变，新增experiments/presence_freshness.py的FreshPresenceGate，版本presence-freshness-experimental-v0.1；没有新的模型、权重、家庭素材或人工标签。

### 时钟与失败边界

- update接受PresenceEvidence及received_monotonic_s；源PTS只负责证据连续时长，本地单调时钟只负责到达新鲜度，两者不直接相减。
- 调用方周期poll(now_monotonic_s)。最后成功到达后严格超过0.5秒时清空确认和连续证据，返回unknown/input_stale；恰好0.5秒仍在预算内。poll不刷新到达时间、不推进源时间、不补造确认。检查间隔决定发现延迟，本轮没有安装后台定时器。
- 恢复输入即使没有经历poll，也检查到达间隔并重新累计完整2/10秒。源时间及本地时钟的已接受最大值位于基础门控外，超时/非法输入不会清掉水位；因此旧PTS不能借重置重放。源时间须严格递增，本地时间可相等但不可倒退。
- 非法数据清空连续性与缓存并抛ValueError，保留此前合法水位；显式reset才开始新会话。未知质量仍是合法输入，结果unknown，不用异常代替质量状态。
- 输出沿用PresenceResult，基础rule_version保持presence-gate-experimental-v0.1，包装层另有WRAPPER_VERSION。所有结果仍production_enabled=false、recording_action=keep；没有停录、告警、写索引或删素材权限。

### 独立验收与冻结回放

Claude Code原生CLI在隔离副本用152.56秒交付代码/RESULT，没有执行测试；Codex另写15项验收并冻结交付快照。相关8份源文件/测试逐一比对，X5实际回读hash与O6N相同。

| 检查 | 实际结果 | 范围 |
| --- | --- | --- |
| O6N | 52/52，0.009秒 | 新15项＋基础门控19项＋哭声14项＋视觉质量4项 |
| X5 | 52/52，0.112秒 | 同一合成输入与源码，不是BPU神经网络调用 |
| 确认/时钟 | 3/5fps源时间网格在原2/10秒阈值确认；本地时钟与源时钟不同偏移仍正确 | 仅合成布尔上游证据 |
| 缺输入 | 连续poll不续租；恰好边界保持，边界后首个可表示浮点即过期；不poll而恢复也重置 | 依赖调用方周期调用 |
| 恢复/错误 | 旧源PTS、倒退时钟、布尔/字符串/NaN/无穷/极大整数被拒绝；不沿用先前确认 | 不推断真实宝宝状态 |
| 冻结56步回放 | 两板输出JSON逐字节一致 | 51次合成离开更新＋5次边界/停顿/重放/恢复调用 |

冻结回放先以5fps给定10秒充分离开证据，源1000～1010、本地100～110；本地110.5仍返回先前确认，110.5001返回unknown且证据时间清空；本地111重放源1010被拒绝，111.1仍unknown，111.2接收源1010.2重新pending_absent。整个序列都不触发停录。

完整输入/输出及8份hash见experiments/public-presence-freshness-results.json。合成输入SHA256 `8925fd41c396aaf91cf2b7bbbd80bd0749494cb42852fd30c685a39b65ae1e2d`；新包装层SHA256 `d48147654125487fa345697491c948112d0ea02f950e20b00d93691d802b6e2a`；新测试SHA256 `f4a0c86e4c9a187f6f6eaccc646fdea736bf051443b17f7ec8f1c3bd0ab8254a`；原门控SHA保持78eefd48c84d19e51fd2a84c820f362e7b1b607300616e079aa67793efad6ab1。这里没有模型或真实数据集hash，因为本轮没有运行或改动模型。

审查中曾截取Claude仍在编辑的中间快照：删除_TOL定义但尚未替换两处引用，测试出现29个NameError子例错误。该快照不是已完成交付，也未复制上板；Claude在CLI结束前自行完成两处修改。最终静态快照首次独立验收52项全部通过，没有以中间错误冒称生产故障或模型失败。所有中间和最终记录分别保留。

### 限制与设备证据

到达新鲜不证明图像新鲜：排队/回放的旧帧仍可能持续到达，当前没有PTS与单调时钟的真实映射、队列年龄预算或模型阻塞监视。只实现调用接口，不是已经运行的看门狗。宝宝身份/床区/离开证据产生器、事件起止持久化、跨unknown缺失区间、返回缓存和空场停录仍未完成。神经网络最终CIX NPU/X5 BPU路线不变，本轮CPU仅执行时间编排/合成验证。

13:05与13:10直接状态检查：O6N采集PID671073、X5 PID17934均active/NRestarts0不变，采集/索引updated_at均前进，仍capturing_unverified/indexed_unverified。盘余量约1839.21/1824.47GiB，未动挂载、分区或录像服务。Claude报告分别12:50:39/12:50:14北京时间generated，qwen3.8-max、advisory_only=true、automatic_actions=false，与实际状态一致。monitoring_validated与事件启用均false，不以健康快照当作72小时完成。

X5隔离目录`/opt/babycare-validation/presence-freshness-20261009-1305`；本地工作单、RESULT、ACCEPTANCE、冻结回放和前后状态位于`~/.local/state/babycare-claude/tasks/20261009-1305-presence-freshness`。源码/文档本地累计，等待日批复用算法PR #3及既有飞书算法子报告XuS5drMOPoaIJZxjjCXc5ygwngd，本轮未新建或外发。

下一步接入真实到达/源时间适配和周期poll，并让事件区间记录明确区分正常结束与输入缺失；冻结回归后先影子运行，不直接赋予停录权。手部原生/硬件预处理、哭声漏检与婴儿真值仍按可用性清单推进。
