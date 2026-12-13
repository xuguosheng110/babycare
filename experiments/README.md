# CPU 效果回放实验

新增[板端验证](../docs/validation-accelerators.md)：X5 YOLO26 s/m真实BPU固定图短测通过，O6N当前驱动未绑定；这与下面的CPU效果验证并行，不代表宝宝事件可启用。

这是独立实验入口，不是实时服务。CPU用于验证效果与输出，最终部署目标为CIX NPU／X5 BPU；不能按CPU速度淘汰m版或降低最终输入画质。语义事件、停录、告警没有接入。

## 环境与模型

实测Python 3.11.15/aarch64；完整环境快照在 requirements-o6n-cpu.txt。基础录像器仍无ML依赖。先装明确的CPU版PyTorch，避免默认包解析下载不适用本板的CUDA依赖：

```bash
uv venv --python python3.11 ~/.local/share/babycare-ml-venv
uv pip install --python ~/.local/share/babycare-ml-venv/bin/python \
  torch==2.14.1+cpu torchvision==0.29.1+cpu --index-url https://download.pytorch.org/whl/cpu
uv pip install --python ~/.local/share/babycare-ml-venv/bin/python \
  ultralytics==8.4.173 numpy==1.26.4 tflite-runtime==2.14.0
```

assets.json固定本轮官方模型、标签、公开样本的URL/SHA256。样本放配置的数据盘，不放仓库。下列目录与UUID替换为自己的已挂载数据盘：

```bash
python3 experiments/download_assets.py --output /media/DATA/babycare/models/cpu-check \
  --storage-uuid YOUR_DATA_DISK_UUID --include-research-audio
```

ESC-50样本为CC BY-NC研究烟测素材，不能直接进入商业产品训练或随产品分发；归属和原录音ID见manifest及上游ESC-50 metadata。YOLO模型适用Ultralytics AGPL-3.0／Enterprise授权，产品交付前落实授权方案。权重与音视频不随此仓库发布。

## 回放

先在目录外准备好文件；脚本只接受存在的本地文件，不自动下载。结果含文件哈希和检测元数据，不含路径/画面，但家庭检测结果本身仍应保存在私有数据盘。

```bash
~/.local/share/babycare-ml-venv/bin/python experiments/cpu_baseline.py yolo \
  --model /media/DATA/babycare/models/cpu-check/yolo26m.pt \
  --source /media/DATA/babycare/validation/clip.mp4 \
  --imgsz 640 --fps 3 --seconds 30 --threshold 0.25 > /media/DATA/babycare/validation/vision.json

~/.local/share/babycare-ml-venv/bin/python experiments/cpu_baseline.py yamnet \
  --model /media/DATA/babycare/models/cpu-check/yamnet.tflite \
  --labels /media/DATA/babycare/models/cpu-check/yamnet_labels.txt \
  --source /media/DATA/babycare/validation/audio.wav \
  --threshold 0.5 > /media/DATA/babycare/validation/audio.json
```

视觉默认3fps，可改5；按视频帧率抽样，逐帧解码但不逐帧推理。当前CFR回放以帧序号/帧率计时；VFR/实时接入需改用源PTS。CPU回放可以慢于实际时长。相邻帧按同类别IoU≥0.3做一对一贪心比较，输出中心位移/置信度差/未匹配数；不是跨遮挡身份追踪器，未匹配不能解释为宝宝离开。通用person与bottle不能直接变成baby与feeding。

音频FFmpeg转16kHz单声道float32，15600样本窗、7680样本步长；不补零伪造完整尾窗。连续两窗Baby cry分数≥0.5只记第一次候选可用时刻；尚无完整起止/合并状态机。此时刻相对文件开头，不是相对人工标注哭声起点。缺音频报错，不能记作无哭声。

脚本不写媒体、不控制录像；stdout重定向前由使用者确认数据盘仍挂载。模型哈希和软件版本入报告。`download_assets.py`校验UUID与哈希、拒绝覆盖；它不是正式存储服务的掉盘保护实现。

实测报告：[CPU验证](../docs/validation-algorithms-cpu.md)。`public-audio-results.json`为16段公开样本的脱敏数值结果。没有家庭素材或家庭框坐标入Git。

## 多模态增量实验

cry_fusion.py消费AudioEvidence/VisualEvidence，验证候选规则及缺失/错位/重复保护；VisualEvidence目前为合成fixture接口，真实视觉提取尚未接入。不能将单独张嘴、睁眼或挥手直接设置为哭闹支持。public-audio-diagnostics.json保存新增多类别与音量诊断。策略与开发集探索边界见[多模态方案](../docs/multimodal-cry-strategy.md)。

音频前处理现保留原始音量诊断，并把重采样过冲限幅到模型要求的[-1,1]。小样本阈值探索可重算：`python3 experiments/cry_ablation.py --reports /media/DATA/babycare/validation/audio-diagnostics`；该目录需有由最新cpu_baseline.py产生、按原公开音频文件名加`.json`保存的16份报告。该比较只属于开发集探索，没有部署任何新阈值。

## X5 BPU有界实验

accelerator-assets.json固定官方代码commit、所用源码SHA256和s/m模型哈希。按清单准备外部rdk-model-zoo目录（保留原LICENSE）、模型和公开bus.jpg；不将权重或图片提交Git。不执行第三方下载脚本或安装系统依赖。X5实测已有hbm_runtime、NumPy、OpenCV、SciPy；依赖未满足时明确失败，不回退CPU。

```bash
python3 experiments/x5_bpu_probe.py \
  --upstream-root /opt/babycare-validation/accelerators-20261007/rdk-model-zoo \
  --source-manifest /opt/babycare-validation/accelerators-20261007/upstream-source.json \
  --model /opt/babycare-validation/accelerators-20261007/yolo26m_detect_bayese_640x640_nv12.bin \
  --model-sha256 5c727aa1ba6adee75fd802d7d05845b77c987df9ec3b907b98a9d0dbffb56269 \
  --image /opt/babycare-validation/accelerators-20261007/bus.jpg \
  --image-sha256 c02019c4979c191eb739ddd944445ef408dad5679acab6fd520ef9d434bfbc63 \
  --output /opt/babycare-validation/accelerators-20261007/m-new-run.json \
  --repeat 20 --fps 5
```

运行器拒绝覆盖已有报告。一次暖机不计时，前处理/推理/后处理分别计时，输出每次框和是否超过周期；不包含图像读盘、视频解码、实时队列或事件时间。固定图重复不增加独立准确率样本数。家庭素材只在授权数据盘验证，X5尚无数据盘时只使用本例公开图。

O6N排障可用`timeout 45 /usr/bin/cix-npu-smoke`运行已有隔离包装器；本轮缺/dev/aipu、init=3，不能报告NPU成功。重载驱动/冷启动须结合采集服务和可用管理权限安排，不在实验脚本内自动执行。

## 真实短视频按源PTS回放到X5

先将pts_replay.py、x5_video_probe.py、x5_bpu_probe.py和cpu_baseline.py放到X5独立实验目录，沿用已验证的官方源码及模型清单，不修改生产采集目录。下例在O6N执行，Python3.11+、FFmpeg/ffprobe；主机、私有配置、数据盘路径由部署填写：

```bash
python3 experiments/run_x5_replay.py \
  --capture-config /etc/babycare/capture.json \
  --source /media/DATA/babycare/validation/local-clip.mp4 \
  --output-dir /media/DATA/babycare/validation/replay-new-run \
  --host YOUR_X5_SSH_ALIAS \
  --remote-root /opt/babycare-validation/accelerators-20261007 \
  --model-manifest /media/DATA/babycare/validation/model-manifest.json \
  --seconds 5
```

模型清单格式沿用accelerator-assets.json的models数组，另存为命令所指定的JSON文件。每次使用不存在的结果目录；运行器验证数据盘与路径、拒绝覆盖证据。最多10秒和256MiB采样帧；超过内存预算明确失败，不偷偷降画质。ffprobe源帧PTS决定选帧，FFmpeg按同帧索引解码；重复/倒退/无效PTS报错，短片缺少计划采样点时标缺失槽位；槽位齐全不证明整个请求区间的音视频完整。

帧通过SSH stdin进入X5内存，X5不写帧或媒体；回传结构化检测结果只在O6N授权盘保存。四组s/m×3/5fps报告保留实际PTS、帧索引、相邻匹配及代码/模型/输入hash。原始结果包含家庭框坐标，不能提交Git或飞书。实验为预解码后顺序回放，report.real_time_validated=false；单帧处理快于帧间隔不是直播/全链路达标。

## CPU/BPU前处理控制

compare_preprocessing.py复用同一5秒/3fps采样包，在X5用固定官方前处理生成逐帧NV12哈希，与O6N显式前处理结果逐项核对；随后CPU运行灰边114、127、127＋NV12往返三组。NV12字节相同不代表BPU内部颜色/归一化已等同，也不证明编译模型与.pt是同一源权重。

复制configs/preprocess-compare.example.json到私有配置，填写上一步已有BPU报告目录和新的结果目录。将compare_preprocessing.py、aligned_preprocess.py连同前述实验模块放X5实验目录；X5只执行--hash-only，不安装PyTorch或保存家庭帧。在O6N使用已有独立ML环境：

```bash
nice -n 10 ~/.local/share/babycare-ml-venv/bin/python \
  experiments/compare_preprocessing.py --config /etc/babycare/preprocess-compare.json
~/.local/share/babycare-ml-venv/bin/python -m unittest discover \
  -s tests -p 'test_aligned_preprocess.py' -v
```

输入包或权重哈希不匹配则停止；结果目录不能已存在。匹配统计沿用同类别IoU≥0.3一对一规则，未匹配框不是带真值的误报/漏报。所有框和逐帧结果只保留数据盘，报告只公开聚合诊断。CPU仅验证效果，本轮不做吞吐选型、不替换生产模型。

## 检测分支与官方后处理控制

compare_detection_heads.py在独立CPU环境读取同一15帧采样包，提取同一权重的one-to-many/one-to-one原始输出，使用固定官方纯后处理函数，并与既有BPU结果对照。公开bus.jpg对照实际导出函数的六路raw张量；不导入或伪造hbm_runtime，不在ARM板运行mapper。conversion-source.json记录需要另行准备的五份上游文件及SHA256，和accelerator-assets.json使用同一commit。

在前处理配置副本中增加preprocess_reports（上轮报告目录），output_dir改成新的不存在目录；source、bpu_reports、models_dir沿用同一批资产：

```bash
nice -n 10 ~/.local/share/babycare-ml-venv/bin/python \
  experiments/compare_detection_heads.py --config /etc/babycare/head-compare.json \
  --upstream-root /media/DATA/babycare/validation/rdk-model-zoo
```

家庭框仅写授权数据盘，public-head-results.json只公开聚合诊断、模型/代码哈希。统一分支不代表预编译.bin来源已可追溯；本轮没有重新执行BPU或通过宝宝事件/量化精度验收。

## 新增音频冻结评测

将audio-holdout-assets.json的72段研究素材放授权盘；通过同一源ID检查与旧16段开发集分离。规则在audio-holdout-protocol.json先固定，报告按片段及原始来源数量解释；不意味着与预训练集无重叠，也不包含家庭配对视频。

```bash
python3 experiments/download_assets.py --manifest experiments/audio-holdout-assets.json \
  --output /media/DATA/babycare/validation/audio-holdout/audio \
  --storage-uuid YOUR_DATA_DISK_UUID --include-research-audio
nice -n 10 ~/.local/share/babycare-ml-venv/bin/python experiments/audio_holdout.py \
  --capture-config /etc/babycare/capture.json \
  --audio-dir /media/DATA/babycare/validation/audio-holdout/audio \
  --models-dir /media/DATA/babycare/models/cpu-check \
  --output-dir /media/DATA/babycare/validation/audio-holdout/new-results
```

沿用既有yamnet.tflite和标签哈希；结果目录须不存在。完整窗口结果保留数据盘，只同步聚合诊断。实际结果与局限见[音频冻结评测](../docs/validation-audio-holdout.md)。

## 连续分段只读抽查

在私有状态文件中取得session_id，选择授权盘上不存在的新结果目录：

```bash
nice -n 10 ~/.local/share/babycare-ml-venv/bin/python experiments/audit_continuous.py \
  --capture-config /etc/babycare/capture.json --session-id YOUR_SESSION_ID \
  --models-dir /media/DATA/babycare/models/cpu-check \
  --output-dir /media/DATA/babycare/validation/capture-audit-new
```

只读取已完成分段列表及首/中/末三处各最多30秒音频；结果包含家庭数据，仅保留授权数据盘。CSV连续不表示解码/语义/墙钟覆盖通过。代码尚未接入后台索引；详见[验证报告](../docs/validation-capture-audit.md)。

## 视觉嘴眼特征候选（CPU可行性）

face_probe.py使用独立环境，避免MediaPipe/NumPy升级影响既有YAMNet；不安装到生产release。使用Python3.11创建新venv并安装requirements-o6n-vision.txt；先检查目标ARM64/Python轮子兼容。从face-assets.json下载两项公开资产到授权盘，可复用download_assets.py --manifest，运行器再次检查SHA256。权重/图像不提交Git或再分发。

私有配置示例（路径由部署填写，权限0600）：

```json
{
  "capture_config": "/etc/babycare/capture.json",
  "assets_dir": "/media/DATA/babycare/validation/face/assets",
  "source": "/media/DATA/babycare/validation/local-clip.mp4",
  "output_dir": "/media/DATA/babycare/validation/face/new-results"
}
```

```bash
uv venv --python 3.11 ~/.local/share/babycare-vision-venv
uv pip install --python ~/.local/share/babycare-vision-venv/bin/python \
  -r experiments/requirements-o6n-vision.txt
nice -n 10 ~/.local/share/babycare-vision-venv/bin/python \
  experiments/face_probe.py --config /etc/babycare/face-probe.json
```

使用新的不存在结果目录；asset/source/output必须在绑定数据盘，空间不足不继续。公开肖像/合成黑图检查后，以源PTS在既有5秒片段按3/5fps同步调用VIDEO任务。仅CPU效果可行性，未测实时吞吐。私有报告含帧索引/PTS/输入哈希及少量表情系数，只留本地；不保存脸网格/身份embedding。subject_verified始终false，cry_pattern为unvalidated，不接入融合或产品事件。聚合结果见public-face-results.json，详细限制见[本阶段报告](../docs/validation-audio-holdout.md)。

## Face Task子网络转换准备

在既有tflite-runtime 2.14.0/NumPy 1.26.4独立ML环境中执行，不修改MediaPipe环境或生产服务：

```bash
nice -n 10 ~/.local/share/babycare-ml-venv/bin/python experiments/face_submodels.py \
  --capture-config /etc/babycare/capture.json \
  --bundle /media/DATA/babycare/validation/face/face_landmarker.task \
  --output /media/DATA/babycare/validation/face/new-submodels.json
```

输入bundle必须匹配face-assets.json，输出不能存在。三个网络在内存中读取，不提取家庭数据；记录输入输出与无默认delegate的算子列表。每个子网一次全零张量调用，blendshape再用非解剖分离点对照；非有限输出明确保留失败状态。运行器使用本版私有_get_ops_details做诊断，不是产品接口。代码/模型hash与结果见public-face-submodels.json，不能将合成CPU结果当PU兼容、有效人脸或哭闹质量。

## 索引提交边界中断实验

```bash
python3 experiments/index_recovery.py --capture-config /etc/babycare/capture.json \
  --output /media/DATA/babycare/validation/index-recovery-new
```

结果目录须不存在且在授权盘validation内。只新建合成会话/占位非视频文件和独立索引库，复用实际索引函数；只对本脚本启动并持有句柄的实验子进程SIGKILL，不触碰生产进程。分别在数据commit前/后等待，确认WAL含页后中断，再查行数/汇总、integrity/foreign_key及重复扫描。不会断电或拔盘；同盘成功不能替代物理故障验证。

## 主码流全图/裁剪视觉控制

face_roi_probe.py沿用face_probe.py的私有配置四字段（capture_config/source/assets_dir/output_dir），source指定既有已完成3840×2160主路片段，output_dir必须是授权盘的新目录：

```bash
nice -n 10 ~/.local/share/babycare-vision-venv/bin/python experiments/face_roi_probe.py \
  --config /etc/babycare/face-roi-probe.json
```

协议固定前2秒、3/5fps、原尺寸全图/同帧640×360/四象限，独立VIDEO状态及0.5阈值；先公开图正对照。四象限不是宝宝区域标定，无脸不得补成正常或离开。媒体/逐帧信息只留数据盘，输出不保存图像/脸网格。该对照没有提供可见性真值或实时吞吐验收。

## 视觉几何门控检查

```bash
nice -n 10 ~/.local/share/babycare-vision-venv/bin/python experiments/validate_visual_gate.py \
  --capture-config /etc/babycare/capture.json \
  --assets /media/DATA/babycare/validation/face \
  --output /media/DATA/babycare/validation/visual-gate-new/summary.json
```

只读已固定公开肖像/权重，输出必须不存在；验证visual_quality.py对缺脸/退化的拒绝及嘴眼特征与哭闹支持隔离。公开图推理和合成音频契约分开计，不能当成真实多模态准确率。逐场景标注/PU转换仍待做。

## 完整分段抽查与未审阅标注模板

```bash
nice -n 10 python3 -m experiments.decode_audit \
  --capture-config /etc/babycare/capture.json \
  --output-dir /media/DATA/babycare/validation/decode-new
python3 -m experiments.prepare_annotations \
  --capture-config /etc/babycare/capture.json \
  --audit /media/DATA/babycare/validation/decode-new/private-report.json \
  --output-dir /media/DATA/babycare/validation/annotations-new
```

抽取条目最多会话的首/中/最新已完成分段，完整解码并限制线程/超时，输出新目录须在授权盘，源文件不改动；只是抽样，不升级生产索引为有效覆盖。packet_timing.inspect_video_packets可辅助核对真实PTS节奏。后一步逐样本重算hash，生成unknown/unreviewed模板及私有来源映射，不能把模板计为已标注数据。标注字段、来源分区及校验入口见docs/annotation-contract.md。

新增本地回放/终端标注（需要本机图形环境运行ffplay；不开放网络端口）：

```bash
python3 -m experiments.review_annotations --capture-config /etc/babycare/capture.json \
  --batch-dir /media/DATA/babycare/validation/annotations-new --index 0
# 默认只检查；真实操作者交互时增加：--review --reviewer local-operator
```

输入必须是prepare_annotations创建的来源批次；播放/保存前重算源hash，变更、缺盘或路径越界则拒绝。逐段填写显式positive/negative/unknown，最后输入SAVE才新增reviews/annotation-序号-随机ID.json；不覆盖原模板、不自动训练或选入评测。合成回归不能冒充人工标签。

## 手部特征候选与子网检查

按hand-assets.json下载并校验公开模型/示例到授权盘。分别运行独立vision与ML环境，不混装依赖：

```bash
nice -n 10 ~/.local/share/babycare-vision-venv/bin/python -m experiments.hand_probe \
  --capture-config /etc/babycare/capture.json --assets /media/DATA/babycare/validation/hand \
  --output /media/DATA/babycare/validation/hand/task-new.json --mode task
nice -n 10 ~/.local/share/babycare-ml-venv/bin/python -m experiments.hand_probe \
  --capture-config /etc/babycare/capture.json --assets /media/DATA/babycare/validation/hand \
  --output /media/DATA/babycare/validation/hand/subnets-new.json --mode subnets
```

Task只读固定公开原图/镜像/黑图；VIDEO控制重复同一静态图，不是实际动作。子网只用零张量，记录真实输入/输出规格和算子，未转换PU。手部几何始终不确认宝宝身份、手口接触或吮吸；不得据此启用事件。报告见docs/validation-hand-landmarks.md。

X5另有独立`x5_hand_smoke.py --output /opt/babycare-validation/hand-new.json`，仅针对hash固定的已安装TROS handLMKs.hbm和合成灰色NV12。已知通用forward失败（resizer模型要求hbDNNRoiInfer），保留失败证据；未实现ROI适配前不要重复把此脚本当成功验证。该模型不是上文MediaPipe bundle的BPU版本。

21时新增`x5_hand_roi.cpp`：用X5安装的头文件执行`g++ -std=c++17 -O2 -Wall -Wextra experiments/x5_hand_roi.cpp -ldnn -o /tmp/hand-roi-probe`。仅在模型SHA与public-hand-roi-results.json一致、且输出目录为新建独立实验目录后运行`timeout 25s /tmp/hand-roi-probe /opt/tros/humble/lib/hand_lmk_detection/config/handLMKs.hbm /opt/babycare-validation/hand-roi-new`。输入固定灰色NV12，单任务5秒上限，3次调用；只用于专用ROI API兼容检查，不解码手点、不接生产服务。保持19时失败记录，不重跑已知不适用的通用入口。

## X5 hand heatmap decoding (2026-10-09)

`x5_hand_roi.cpp` accepts either the original bounded gray128 check (`model output_dir`)
or the official 960×544 NV12 sample and one given ROI
(`model output_dir nv12_file left top right bottom`). Compile on X5 with
`g++ -std=c++17 -O2 -Wall -Wextra experiments/x5_hand_roi.cpp -ldnn -o /tmp/hand-roi-probe`.
Create a fresh private output directory, check the model/sample hashes in
`public-hand-decoded-results.json`, and wrap each invocation in a 25-second timeout.
The official sample's normalized ROIs are `[182,12,381,185]` and `[626,212,805,443]`.
This does not find hands automatically and does not open a camera or ROS subscriber.

To decode a dumped aligned buffer, pass
`{**native["output_props"], "roi": native["roi"], "output_bytes": native["output_bytes"]}`
and the buffer bytes to `experiments.hand_heatmap.decode_heatmap`.
Only the checked SHIFT/int8/NHWC model format is supported. Padding is excluded;
heatmap values can exceed 1 and are not probabilities. No hand-presence, baby identity,
hand-mouth contact or sucking label is emitted. The reference algorithm is adapted
from Apache-2.0 D-Robotics code; its license is in `vendor/D-Robotics-hand-lmk-LICENSE`.
See `docs/validation-hand-landmarks.md` for the actual hardware/reference checks and
remaining runtime-version, upstream detector and infant-scene limitations.

## Experimental presence timing gate

`presence_gate.py` consumes explicit upstream quality/identity/departure evidence; it does not derive baby presence from YOLO person boxes. Default source-time durations are 2s present, 10s absent and maximum adjacent gap 0.5s (3–5fps). Unknown evidence, moving camera, invalid ROI or a gap break continuity. `evidence_since_s` and `confirmed_at_s` describe an evidence run, not a complete departure event. Outputs always keep recording and remain production-disabled. Run `python3 -m unittest discover -s tests -p "test_presence_gate.py" -v`. `presence_freshness.FreshPresenceGate` wraps this gate with injected arrival-monotonic time: `update(evidence, received_monotonic_s)` and scheduled `poll(now_monotonic_s)`. A gap strictlyover0.5s expires cached states; polls do not advance source evidence or refresh arrival. Source/local highwaters survive stale/error; explicit reset starts a new session. Caller must schedule polls; no background watchdog is installed, and arrival freshness does not prove media/queue age. Both boards passed52 related synthetic tests (15new freshness+37regressions); no model inference or infant quality claim. See [report](../docs/validation-presence-gate.md) and `public-presence-freshness-results.json` for the56operation replay.

## X5 automatic hand ROI chain (public-only)

After sourcing `/opt/tros/humble/setup.bash`, run `python3 experiments/x5_auto_hand_probe.py --output /opt/babycare-validation/NEW-DIRECTORY --fps 3` (or5). Output must be new; pinned installed models/programs and the official public NV12 are hash-checked. Run only one probe at a time (ROS domain212), with no cameras or production services. Seven static/gray observations exercise two BPU nodes; missing responses are failures. Native input still yields2hand boxes but onlyone21point set because an expandedROI exceeds the official255px limit. Optional `--public-scale three-quarter` downsizes only the pinned public fixture to720×408 and pads at(120,68); this producedtwo21point sets per public frame. `inverse_public_point(x,y,mode)` maps content coordinates back and returnsNone for padding. Nearest-neighbor loses detail. Transform ranonce before replay (~0.46s onX5), so2.9916/4.9745fps repetition excludes live per-frame resize and is not sustained throughput. NoSDKbounds were relaxed; allproduction flags remainfalse. For the follow-up control, add `--resize-backend numpy --transform-each-frame --cycles 5` with `--fps 3` or `5`: each of35frames (20public/15gray) executes the same selectedscale,hashing andmessage construction inside the framebudget. Actual2.9972/4.9959fps, warm publicresize median20.26ms; bytes and all40publichand point/score outputs match the11hreference. OptionalNumPy is CPU preprocessing; both neural models still useBPU. No camera/decode or infant quality is implied. See `public-hand-preprocess-results.json`. See validation-hand-landmarks.md, public-auto-hand-results.json and public-hand-scale-results.json.

## 编码前后音频时钟回放（2026-10-16）

`python3 -m experiments.preencode_clock_probe --capture-config /etc/babycare/capture-company-usb.json --output-dir /mnt/babycare-data/babycare/validation-NEW/preencode --seconds 10`

从完成CSV选择输入，校验绑定盘，派生AAC保留全新私有目录；公开仅分阶段统计。原始ALSA没有被观察，根因/实时推理保持未知或关闭。默认处理预算45秒、最多120秒，不含前后完整源哈希；stderr收集8MiB硬限额。详细真实/合成证据及边界见docs/validation-preencode-clock.md。
