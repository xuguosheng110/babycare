# V-STREAM-EPOCH-20261009：X5启动PTS边界

2026-10-09 23时，BC-STREAM-EPOCH-20261009-2305，基准a9c8156。仅X5主线，不新增S/O6N加速测试。

## 行为与范围

新增实验StreamEpoch：启动、会话变更、PTS重复/倒退、源或到达间隔超过0.5秒均切换世代，边界输出unknown并要求下游重置时间证据与待消费帧。边界帧不计入时间证据；有序后继仅满足顺序条件，clock_mapping_valid始终false，不能伪造采集年龄。音频/视觉应各自持有实例，不互相唤醒。始终全量录像、禁删。尚未连接实际解码器、队列或事件门控，不声称生产已自动恢复。

## 执行、失败与独立验收

实际Claude Code 2.1.293 / glm-5.3，首次默认effort在240秒超时且未交付源码；限定low重试40.41秒完成，独立审查发现派生大整数差值OverflowError，修复30.52秒。错误输入在状态变更前拒绝，测试覆盖重连、双边界、倒退/重复、阈值、输入与派生溢出、精确大整数以及不授权时钟/删除。

Codex本地12项新测试＋12项既有PTS回归通过；X5 Python3.10的12项新测试通过（0.009秒），远端源码哈希相同。测试只检验时序契约，没有新增模型或BPU调用。隔离部署目录/opt/babycare-validation/stream-epoch-20261009-2305，不修改运行服务。

## 真实元数据回放

复用19时X5真实IPC子码流的默认/copyts各120帧数字时间戳（无图像/音频外传），本地和X5输出一致：各2个世代，索引0启动unknown，索引1 PTS倒退unknown，后118帧顺序条件通过。没有把原流120帧全部判正常，也不把后118帧作为真实宝宝事件/低延迟通过。原始输入SHA256与边界明细见experiments/public-stream-epoch-results.json。

## 设备与下一步

检查时X5采集PID17934、O6N既有采集PID671073，均active、NRestarts=0，采集和索引心跳推进。两端Claude健康记录实际模型均为glm-5.3，仅建议无自动动作。X5剩余约1818.58GiB。O6N只读取健康，不开展其开发。未重启录像、删除素材或改盘。

下一步在X5真实解码影子循环消费世代重置信号、清空待推理帧并断开事件证据，继续解决源时钟可信度，接入YOLO26M BPU与独立音频；USB扇出、事件质量及72小时仍待验。本轮无新宝宝标注，哭声既有漏检和吃奶/玩耍/吮吸缺口不变。

## SHA256

- experiments/stream_epoch.py: `518d78490ec4cc063260cd9c53c68d3255e23ca4bf0076d08e3888f46053150b`
- tests/test_stream_epoch.py: `e9da32eb5a475e6403f736125c38a808901089fc02d9f80d266d6195e230c220`
- experiments/public-stream-epoch-results.json: `487ed36b76355cd0bfd6055e280b6b3044b09816d42102131dab31b9d67ea5e3`
