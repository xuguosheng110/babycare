# USB双模态并行输入诊断（2026-10-12）

## 实现与边界

新增experiments/parallel_input_probe.py：只读UUID绑定盘最新已完成CSV分段，启动两路独立FFmpeg消费者。视觉3/5fps、原图尺寸RGB；音频16kHz单声道PCM连续解码，不依赖视觉或声音触发。仅接收framehash时间/大小/哈希元数据，不保存额外音视频。两路分别输出decoded/unknown、超时或缺轨错误；原文件变化使两路unknown。输出私有证据含源码/输入SHA256，公开报告去除媒体路径及哈希。

这是**分段回放输入探针**，不是实时V4L2扇出，也没有执行YOLO26M、YAMNet或语义候选。两个进程各解码同一文件，保留原720p尺寸；性能数据不等于实时推理吞吐。模型版本、规则和生产release未变。

视觉fps滤镜可填补源采样空洞，所以明确标resampled_grid_not_source_timing；输出规则不证明源流连续。音频按解码帧区间检查1ms容差，decode状态和timing_status分开；当前discontinuous不能当作已验连续模型输入。所有结果clock_mapping_valid/inference_enabled/semantic_quality_validated均false。

## 真实板端结果

核对RDK X5 V1.0、EMEET PIXY 328f:00c0。现行release仍20261010-company-usb；未重启采集、未占用第二USB端点、未改HID。用户10月10日的物理跟随确认保留，没有本轮新的现场跟随验收。

最终两次读取同一真实已完成分段的前10秒；当时CSV快照2721段。每个消费者退出0、错误输出0，源fingerprint不变。

| 请求 | 视觉帧 | 音频解码帧 / 样本数 | 两路总墙钟耗时 |
| --- | --- | --- | --- |
| 3fps | 30 | 469 / 160009 | 2.356201秒 |
| 5fps | 50 | 469 / 160009 | 3.097763秒 |

两次音频输出一致：首PTS0.007秒，末端10.007秒；大于1ms的空洞77处、重叠67处，最大空洞3ms、重叠2.75ms。它们是解码后时间线观测，尚未区分源采样、封装时基量化、重采样影响，不推断已丢失相同长度的真实声音。10月10日100ms包时间诊断与本轮1ms解码区间诊断对象/门槛不同，不能将两次结果说成回归失败或已经校准同步。

启动检查旧会话2718条分段、末端163080.021354秒（约45小时18分），只证明CSV元数据跨度；72小时及全量有效音视频覆盖未通过。真实媒体仅留板端，未上传。证据在/mnt/babycare-data/babycare/validation-parallel-input-20261012，final-3fps/final-5fps为最终版本，real-3fps/real-5fps保留早期诊断。

## 测试与复现

七项专项测试覆盖并行启动屏障、一路缺轨另一路成功、超时unknown、源变化、预算约束与时间线解析；缺音轨/缺视频使用真实FFmpeg合成文件，不能称真实设备故障注入。最终板端全套255项全部通过、无跳过，53.500秒，见当日日报。

在独立源码副本根目录：

```sh
python3 -m experiments.parallel_input_probe --capture-config /etc/babycare/capture-company-usb.json --output-dir /mnt/babycare-data/babycare/validation-NEW/parallel --seconds 10 --fps 3
```

只接受全新输出目录、绑定盘、完成CSV条目；时长最多60秒、每路超时最多120秒。停止使用此探针即可回退，不需重启采集。下一步处理音频源/解码时间关系与间断unknown，再接有界消费者和模型；实时单采集扇出、预览、宝宝语义质量及72小时仍待验。
