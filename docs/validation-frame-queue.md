# V-FRAME-QUEUE-20261009：推理输入最新帧队列

任务 BC-FRAME-QUEUE-20261009-1700；2026-10-09北京时间17时。基线99aa638cf4aab268d98304c10ba074e254480d8b。结论：实验组件及合成联动验收通过，未接生产采集或推理，不代表实时监护、宝宝事件或72小时验收。

## 范围、执行和版本

Claude Code 2.1.293／阿里qwen3.8-max在隔离源码目录实现 `babycare/frame_queue.py`，版本 `latest-frame-queue-experimental-v0.1`。Codex独立编写16项测试并联跑52项既有presence/新鲜度/哭声融合/视觉门控回归。CPU只执行队列/时钟编排，本轮没有神经网络、模型权重或NPU/BPU调用；最终推理路线仍是CIX NPU/X5 BPU。本轮未重复已有静态手图推理。

`QueuedFrame`包含frame_id、source_pts_s、captured_monotonic_s及不透明内存payload。`LatestFrameQueue`只保留一个待处理引用；offer用最新合法帧覆盖旧帧，take拒绝超出年龄预算的帧。容量1不等于绝对内存上限，也不限制上游或正在推理的payload。payload不写日志、不序列化。

- 仅适配器明确给出 `clock_mapping_valid=True` 才接受；这个标志本身不能证明映射可信。
- 源PTS须严格递增、采集单调时刻不倒退且不超出当前时刻；两种时钟不直接相减。已消费PTS仍保留水位，拒绝重放；新流需新实例。
- 单调时钟在锁内读取；无效/回退时抛ValueError，队列与计数不变。非法输入保留现有合法待处理帧。
- 年龄默认0.5秒、边界相等允许；超过则拒绝，分别记录accepted/replaced/expired/rejected/delivered/pending。expired同时包含入队前过期与消费前过期，不能普遍用它推导accepted守恒。
- 队列丢帧后，presence门控仍检查源时间/到达间隔；缺失不能拼成连续2秒在场或10秒离开，所有结果仍 `production_enabled=false`、`recording_action=keep`。

## 实际检查与失败修复

初始Claude执行164.43秒退出0。Codex自己的测试脚本首次缺括号，先修复语法再测行为；随后15项检查中1项发现有效整数PTS `2**53+1` 经float存水位后被舍入，导致同值重放误通过。Claude按REPAIR.md用23.90秒保留原始已验证数值；再补缺帧联动测试，最终16项新测试全部通过。

| 范围 | O6N | RDK X5 |
| --- | --- | --- |
| 16项队列/联动＋52项既有回归 | 68/68，0.026秒 | 68/68，0.153秒 |
| 同版本文件 | 独立accepted-source快照 | 11个源码/测试文件SHA-256回读一致 |
| 500次offer并发检查 | 线程收尾、顺序与计数通过 | 线程收尾、顺序与计数通过 |

隔离X5目录 `/opt/babycare-validation/frame-queue-20261009-1700`，未写运行中的发布目录。没有变更录像/存储实现，因此运行与此次变化相关的检查，没有以整库重复测试增加验收范围。

## 两板真实时钟、合成元数据短测

每轮用真实单调时钟和生产/消费线程，20Hz生成40个**元数据帧**（约2秒输入），消费者设3或5Hz。年龄预算0.25秒，无图像、解码和模型。正常段结束后另入队1帧，等待0.3秒再消费，确认过期丢弃。elapsed包括正常段、线程收尾与额外停顿，不是模型fps。

| 设备/消费目标 | 正常段交付/替换 | 最大交付年龄 | 额外停顿后 |
| --- | --- | --- | --- |
| O6N 3Hz | 7/33 | 52.69ms | expired=1，交付仍7 |
| O6N 5Hz | 11/29 | 52.67ms | expired=1，交付仍11 |
| X5 3Hz | 7/33 | 54.22ms | expired=1，交付仍7 |
| X5 5Hz | 11/29 | 56.06ms | expired=1，交付仍11 |

四轮正常段均accepted=40、expired/rejected/pending=0；额外帧后accepted=41，pending=0，所有线程退出。上述年龄只覆盖合成入队至取出后的观测，不能外推摄像头采集、网络缓存或模型完成的总延迟；实际操作系统负载变化也可能改变短测结果。

联动测试先形成在场/离开状态，再连续生产6次而不消费（间隔1.2秒），替换5帧；恢复消费的新帧虽然新鲜，门控仍转unknown/pending，不能沿用此前确认状态。

## 复现与哈希

仓库根目录执行以下命令，仅生成内存元数据，无设备、媒体、云或服务操作：

```bash
PYTHONPATH=tests python3 -m unittest test_frame_queue test_presence_gate test_presence_freshness test_cry_fusion test_visual_quality -v
python3 -m experiments.frame_queue_probe
```

真实时钟短测依赖调度条件，超时/过期失败应留证据，不能修改计数掩盖。冻结测试代码定义合成数据，无单独媒体数据集；实际时钟不属于可逐字节重放的数据。完整结果与11文件哈希见 `experiments/public-frame-queue-results.json`。

| 文件/合成协议 | SHA-256 |
| --- | --- |
| babycare/frame_queue.py | `124f90e36bb6041c25c3821da07577637d264636064d594607439ce3b38e147b` |
| tests/test_frame_queue.py | `e10e4939894b0581a50256db30472a0ccae85142467dcd273a8163e00c6b96d0` |
| experiments/frame_queue_probe.py | `62ff3697afcab219bce3076c3c5e5fc802a7bef0405e777a9b36121e6e4cae50` |
| experiments/presence_gate.py | `78eefd48c84d19e51fd2a84c820f362e7b1b607300616e079aa67793efad6ab1` |
| experiments/presence_freshness.py | `d48147654125487fa345697491c948112d0ea02f950e20b00d93691d802b6e2a` |

## 设备复核、限制和下一步

17:00至17:10前后检查，两板采集和索引时间戳均推进；O6N PID671073、X5 PID17934保持不变，NRestarts均0，状态active。O6N剩余1836.64GiB、X5剩余1821.90GiB。Claude健康输出仍generated/advisory_only=true/automatic_actions=false，未作为操作授权。两板仍是capturing_unverified与indexed_unverified，monitoring_validated=false、event_detection_enabled=false；这些心跳不证明媒体完整解码或连续有效覆盖。

本轮没有部署新服务、停止录像、读写家庭媒体或修改硬盘。真实解码PTS映射、队列与硬件推理接入、推理完成期限、周期poll、身份/可见性/床区证据、事件区间和72小时质量仍未完成。下一轮优先限定的真实时间戳/影子输入适配，不能把刚收到的旧视频当成新画面；在完成映射与回归前保持拒绝不可信输入。宝宝/成人手关联和真实配对标注继续作为独立质量门槛。

报告和源码本地累计，等待每日批量更新既有算法PR #3及飞书算法阶段子文档XuS5drMOPoaIJZxjjCXc5ygwngd，不另建小PR/重复文档；本轮尚未外部同步。
