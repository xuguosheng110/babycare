# 音频包时钟与解码样本对照（2026-10-14 18:00）

本轮推进T16a：新增只读experiments/audio_clock_audit.py，把包的声明时长、相邻DTS差和原生解码帧的样本时长分开检查。包区间相接不能当作连续模型输入的证据。原采集、HID、模型和1ms窗口保护规则不变。

## 结论与边界

两个真实完成分段均观察到：包覆盖检查无间隙/重叠，但解码帧的时间增量与nb_samples/sample_rate不同；唯一文件位置及精确PTS配对后，内部差异和包duration、相邻DTS差对应。因此，差异在已封装的时间线中即可观察到，不能归结为仅16kHz转换产生。尚不能区分硬件采样、ALSA读入调度、编码前时钟或封装处理，更不能推断实际丢失了同等长度的声音。没有修复或重写时间戳，没有启用实时推理。

与此机制一致，[FFmpeg 4.4 MOV源码](https://ffmpeg.org/doxygen/4.4/movenc_8c_source.html)的get_cluster_duration和mov_write_stts_tag使用相邻DTS差构造时长；这只解释为什么包覆盖检查不足，不证明差异由封装器制造。[FFmpeg 4.4音频输入源码](https://ffmpeg.org/doxygen/4.4/alsa__dec_8c_source.html)涉及系统时间、设备delay和时间滤波，后续须取得封装前配对观测再判根因。

## 真实证据

再次核对RDK X5 V1.0、EMEET PIXY 328f:00c0和绑定盘。旧样本取自10月12日已验证输入，SHA256与历史报告相同；新样本取本次完成CSV。源文件fingerprint前后不变，两个探针退出0、错误字节0；只处理前10秒附近的完整音频包，不上传媒体。

| 检查 | 旧样本 | 新样本 |
| --- | --- | --- |
| AAC包 / 原生解码帧 / 精确配对 | 469 / 469 / 469 | 469 / 469 / 469 |
| 采样率 / 解码样本数 | 48000 / 480256 | 48000 / 480256 |
| 包覆盖 >1ms间隙 / 重叠 | 0 / 0 | 0 / 0 |
| 原生解码样本时钟 >1ms间隙 / 重叠 | 78 / 68 | 74 / 59 |
| 最大间隙 / 重叠 | 3.020833 / 2.708333ms | 2.812500 / 2.791667ms |
| 内部可对照帧 / duration不一致 | 467 / 145 | 467 / 133 |
| 内部相邻DTS与样本残差同时印证 | 145 | 133 |
| 配对缺失 / 歧义 | 0 / 0 | 0 / 0 |

新样本再经既有独立输入探针：16kHz音频469帧、159946样本、132次窗口重置、可用窗口0；视觉3fps独立完成30帧，退出0。没有从视觉帧数推断源视频时间连续。原生ffprobe按完整包读取，既有ffmpeg输出按10秒裁切并重采样，样本数和首尾处理不同，不能按数量接近声称逐帧完全一致。

快照6099个完成分段只表示清单规模，不证明全程画面、声音或真实72小时覆盖有效。生产采集仍是20261010-company-usb，未重启，NRestarts=0；没有第二进程占用USB，没有HID操作、媒体清理、格式化或保留策略变更。

## 实现与验证

- 使用有理数计算；兼容4.4的pkt_pts和新版本的pts，字段冲突直接拒绝，不以best-effort时间替代直接PTS。
- 只用唯一pos/pkt_pos且精确PTS一致的观测配对；缺失/重复位置列出不足或歧义，不按数组次序猜配。
- 首尾以及带side data的当前/相邻帧与包不作内部归因；裁切/预卷不会单独触发内部归因。单帧duration不一致与相邻边同时印证分列。
- 超时、坏JSON、缺音轨、时间倒退、采样率变化、源变化等保留unknown；stderr非空不生成肯定结论。最多60秒区间、120秒进程超时、16MiB元数据读入限制；不读取PCM payload、不补零、不重采样修复。
- 最终板端全套316项通过、无跳过，58.383秒；其中31项专项全部通过，包含真实FFmpeg生成的合成AAC版本兼容测试。合成测试只证明工具兼容。PC30项通过、1项因缺工具跳过，板端补齐该项验证。

首次完整测试包遗漏deploy目录，造成测试导入失败；补齐测试副本后重新运行，失败日志保留。初次探针的4.4 side-data节名不兼容也按unknown保留；改用4.4实际支持的side_data后才取得上述最终证据。

私有证据：绑定盘validation-audio-clock-20261014-1800下的source、final-old-private.json、final-latest/private-report.json、latest-parallel-private.json、clock-tests.log和tests-final.log；包含输入/源码hash及早期失败记录。公开聚合见experiments/public-audio-clock-results.json，不含媒体路径或输入hash。

## 复现、回退与下一步

在独立源码副本中运行，输出目录必须全新且在绑定盘内：

```sh
python3 -m experiments.audio_clock_audit --capture-config /etc/babycare/capture-company-usb.json --output-dir /mnt/babycare-data/babycare/validation-NEW/audio-clock --seconds 10
python3 -m unittest discover -s tests -v
```

停用该实验入口即可回退，不涉及生产采集迁移。下一步设计单路采集的封装前ALSA样本数/时间戳观测，与编码包配对定位时钟来源；连续性证据足够后再接有界PCM窗口及实时独立消费者。宝宝语义质量、物理音画标定、跟随重启恢复和真实72小时仍未通过。
