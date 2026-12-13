# 音频窗口连续性保护（2026-10-14）

## 实现

babycare/audio_windows.py为标准库、仅元数据门控。输入PTS和样本长度必须使用同一样本时钟；probe只接受1/16000 timebase。默认窗口15600样本（0.975秒）、步长7680（0.48秒），与既有音频基线输入规格一致；相邻帧偏差绝对值超过16样本（1ms）时丢弃待组窗口并重新积累。倒退、重复PTS或无效帧拒绝并清空待组证据；每个流/分段新建实例，不跨世代延续。

这里的discarded_pending_samples仅是诊断计数，不删除音频或录像。没有补零、时间拉伸、复制样本或重新编码；没有读取/缓存PCM payload，也没有调用模型。eligible_windows只是计数上可组成窗口，绝不是有效声音、语义结果、可信实时年龄或安全证明。1ms沿用上轮诊断容差，尚非经传感器标定的最终规则；容差内允许的抖动也不证明物理时钟可靠。

已接入experiments/parallel_input_probe.py的音频framehash解析，两路仍独立。视觉fps网格规则不证明源PTS连续。新代码只在隔离源码运行，生产release仍20261010-company-usb；录像服务、HID、索引、模型及保留规则未改。

## 真实证据

身份重新核验RDK X5 V1.0、EMEET PIXY328f:00c0。旧样本来自10月12日最终报告，输入SHA256重新比对一致；新样本从完成CSV选择。各只读前10秒，两个样本的源fingerprint均未变，解码退出0、错误输出0。

| 样本 | 16kHz样本数 | >1ms空洞/重叠 | 窗口重置 | 可用窗口 | 视觉帧 |
| --- | --- | --- | --- | --- | --- |
| 旧样本 | 160009 | 77 / 67 | 144 | 0 | 30 |
| 新样本 | 160036 | 78 / 68 | 146 | 0 | 30 |

新样本最大空洞2.9375ms、重叠2.8125ms；旧样本3/2.75ms，和前轮一致。仅有大量解码样本不能当作连续窗口可用，门控正确保留窗口不足，未生成哭声或其他语义候选。

同一旧样本补做48kHz单声道PCM framehash对照：469解码帧、480027样本，大于1ms空洞78次/重叠68次，最大3.020833/2.708333ms。由此可排除“全部异常只在16kHz重采样时才产生”，但不能区分USB采样、封装时间基、解码时钟等根因，也不说明实际丢失了相同长度声音。没有修改生产采集时钟或放宽容差掩盖问题。

新快照5948完成分段、末端356880.021354秒，约99小时8分只是CSV元数据跨度。未全量解码、验证冻结/静音、跨段音画同步或完整覆盖；即使跨度超过72小时，72小时有效监护验收仍未通过。

私有证据在/mnt/babycare-data/babycare/validation-audio-windows-20261014：source、tests-final.log、old-private.json、latest/private-report.json；含源码/输入hash，compare.py保存48kHz对照过程。脱敏聚合为experiments/public-audio-window-results.json，真实媒体没有上传。

## 测试与复现

板端最终263项全部通过，无跳过，54.863秒。新增8项检查覆盖连续输入窗口数、空洞/重叠不桥接、容差边界及负预卷、大帧、倒退/无效帧清空、预算拒绝、framehash集成与错误timebase。合成契约与上表真实回放分别记录，不冒充物理故障或模型精度测试。

在隔离源码根运行既有入口：

```sh
python3 -m unittest discover -s tests -v
python3 -m experiments.parallel_input_probe --capture-config /etc/babycare/capture-company-usb.json --output-dir /mnt/babycare-data/babycare/validation-NEW/windows --seconds 10 --fps 3
```

绑定盘与完成分段检查沿用探针，输出目录必须全新。停用实验探针即可回退，无需重启录像。下一步比对AAC包时间、解码帧时间和设备采样时钟，定位毫秒级间断；再验证有界真实PCM窗口、实时独立音视频消费者与模型。单采集扇出、真实语义质量、物理音画同步、跟随重启恢复和72小时仍未通过。
