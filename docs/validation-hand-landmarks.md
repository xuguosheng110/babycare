# 手部关键点候选与X5 BPU验证记录

本地更新2026-10-09 15时：X5公开图0.75缩放控制输出双手各21点；同字节NumPy逐帧预处理已计入35帧BPU短测并达到约3/5fps。真实摄像头/解码/长期队列、小手细节与婴儿事件仍待验，原尺寸仍只有单手点。01至09时报告已同步飞书revision30，11/15时增量等待日批；下面旧版本号保留历史含义。

飞书既有哭声/视觉子报告已同步并读回rev21；总方案rev198、加速器报告rev20。保留同阶段历史与入口，未新建重复文档。

2026-10-08，北京时间19时。推进“手靠近口部/疑似吮手指、玩耍与互动”的共享手部特征候选。只读取固定公开图和模型，没有读取家庭视频或更新生产模型。结果复用总方案下既有哭声/视觉子报告归档，不创建重复报告。

## 模型与试验条件

选用MediaPipe Hand Landmarker float16 v1 bundle；依据[官方Python接口](https://developers.google.com/edge/mediapipe/solutions/vision/hand_landmarker/python)运行，公开图片来自[官方示例](https://github.com/google-ai-edge/mediapipe-samples/blob/main/examples/hand_landmarker/python/hand_landmarker.ipynb)。来源URL与下载内容SHA256固定于experiments/hand-assets.json，模型/图片不进入Git；正式产品再分发授权尚未核验。

O6N CIX ARM64，独立vision环境MediaPipe1.1.0、NumPy2.4.6，显式CPU delegate；Task运行num_hands=2，detection/presence/tracking阈值均0.5。独立ML环境tflite-runtime2.14.0、NumPy1.26.4，用两线程、禁用默认delegate，分别调用两个子网络一次全零张量。CPU用于可运行性与效果流程核验，最终部署目标仍CIX NPU/X5 BPU。

| 资产 | SHA256 |
| --- | --- |
| hand_landmarker.task，7,819,105字节 | fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1 |
| woman_hands.jpg，67,719字节 | 70cbeb38e198c9862202e0979c21a99b40ca980d3e7b250176c85b1636a40f12 |
| 960×640×3黑图张量 | 8df6d450b5a7cb358b9e8373af9fd9304e5912389c644f6c4bc66068380e88a3 |

## 实际结果

| 检查 | 实际输出 | 边界 |
| --- | --- | --- |
| 公开原图 IMAGE | 2只手，各21个图像点＋21个world点，数值/几何检查通过；调用约0.123366秒 | 不证明婴儿、手口关系或标注精度 |
| 水平镜像 IMAGE | 2只手，几何检查通过；约0.082168秒 | 未验证左右手语义翻转或镜像等变精度 |
| 黑图 IMAGE | 0只手，状态no_hand；约0.030828秒 | 缺手不补成“没有吮吸” |
| VIDEO API，3/5fps时间戳 | 同一公开静态图重复3＋5次，8次均2只手，输出有限 | 合成时序调用，不是真实视频、动作追踪、实际3～5fps吞吐或遮挡恢复验收 |
| 两个子网络 | 两次全零输入CPU真实invoke完成，所有输出有限 | 合成tensor检查，不是完整Task前后处理复现或PU兼容 |

共11次Task调用与2次子网invoke，分开计。Task日志包含feedback tensor不支持与NORM_RECT/IMAGE_DIMENSIONS投影提示；已记录，不将“没有异常退出”当作坐标精度通过。耗时含当前机器负载等影响，只是单次调用记录，不用它筛除模型或推断最终PU速度。

新增hand_quality.py检查21×3维度、归一化图像xy、world点有限性、非退化范围和左右手分类格式；面积1e-6只作数值保护，尚无婴儿尺寸门槛。任何几何可用结果仍subject_verified=false、hand_mouth_contact=unknown、finger_sucking=unknown。不关联左右手到宝宝身份，不按二维距离宣称嘴部接触或吮吸，也未给哭闹融合提供动作支持。

4项新单元测试通过：正常几何不变为语义确认；缺手/输出组数不匹配；错误维度/非有限/退化/越界；异常handedness。未更改录像/存储核心，本轮只运行相关4项；此前全套78项76通过2跳过的记录保留，不冒称本轮执行了82项。

## 子网与加速器入口

| 子网 | 输入 | 输出形状 | 本轮含义 |
| --- | --- | --- | --- |
| hand_detector.tflite | float32 [1,192,192,3] | [1,2016,18]、[1,2016,1] | 候选手掌检测网络，需复现anchor/解码/NMS等Task处理 |
| hand_landmarks_detector.tflite | float32 [1,224,224,3] | [1,63]、[1,1]、[1,1]、[1,63] | 需固定旋转ROI/归一化/投影以及各输出语义，不能只改输入尺寸就当Task兼容 |

网络hash：detector `945f713bc23570bd4ed60f848c401dc8eaf95713183d43ba14cf12e467d27a7d`；landmarks `6acda74af3fbf40e68265c20c7394b2bad81a16a481dcd79ad7a081887c3d6b9`。算子清单包含DEQUANTIZE、卷积、深度卷积等；检测网络另含PRELU/PAD/RESIZE_BILINEAR，关键点网络另含MEAN/FULLY_CONNECTED/LOGISTIC。完整计数/张量规格在公开JSON，不能仅凭算子名称断言CIX/X5支持。

CIX驱动未绑定、X5可追溯转换工具链尚未闭合，沿用validation-accelerators.md已有阻塞，未重复空测或重启设备。本轮无新PU产物、量化结果、婴儿关键点精度或事件启用。

## 代码、设备状态与下一步

hand_probe.py SHA256 `e50f9ed1768fda5815b47ec055bc59d956e42c80cd40d10c9da1566f90328dbf`；hand_quality.py SHA256 `d4b2cdfad1ca7469ce35bd3bd0d1247b564b8b6c95b246c570ea02842a74bbe8`。完整结果在授权盘validation/hand-landmarks-20261008/task-results.json及subnet-results.json，公开镜像experiments/public-hand-results.json不含家庭信息。

19时读回O6N采集capturing_unverified，PID671073、NRestarts0；独立索引indexed_unverified且时间新鲜。X5仍waiting_disk/waiting_storage；两端DSH generated、automatic_actions=false，仅建议，尚未读取索引状态。未干扰原片录像，仍无72小时有效覆盖结论。

下一步：取得本地宝宝/成人/手嘴可见性与接触负例标注→同帧脸/手匹配与ROI回放→区分手近嘴、疑似接触和可确认吮吸→真实时序误检/漏检评测。几何特征可共享给玩耍/照护互动，但时序分类器尚未实现；奶瓶靠近口部与母乳仍需独立候选/人工确认。可追溯子网转换与Task编排对照并行推进，模型/规则保持未启用。

## 同轮X5已装手部ROI模型：加载通过、推理失败

另外定位到X5已安装的官方TROS hand_lmk_detection 2.4.1（deb版本2.4.1-jammy.20241225.040439），不是上述Google bundle的转换产物。[官方说明](https://github.com/D-Robotics/hand_lmk_detection)要求图像和上游手框；本轮未启动其ROS摄像头/网页服务，也未升级系统依赖。

只读加载handLMKs.hbm成功：3,342,336字节，SHA256 `768873724ca96a1b1d1cdca4c44edb0582bc36e7e5d201ea15721bdcec8d8a9c`；输入元数据uint8 NCHW [1,3,128,128]、NV12_SEPARATE；输出int8 NHWC [1,32,32,21]。新建独立实验使用均匀灰色NV12合成输入（hash `8c8362c09e7c37cf08d4d8d2b5b308f9d187a07803516cf2331e15661653ebdb`），首次通用pyeasy_dnn.forward调用明确失败：`hbDNNInfer not support resizer model, please use hbDNNRoiInfer`。成功推理次数为0，计划3次在首次失败后即停止，未重复空测。

结论是通用推理入口与该resizer模型不匹配，下一步需按厂商hbDNNRoiInfer/ROI输入契约适配，不能将128×128普通张量直接视为可推理接口；也不能据此宣称X5不支持所有手部模型。另有HBRT运行库3.15.55.0与模型构建3.15.47.0不一致警告，模型源权重/量化链和正确性仍未闭合。没有成功BPU手关键点结果，更不是MediaPipe与BPU同权重对照。

实验脚本x5_hand_smoke.py SHA256 `535af819c8d7adff9fd068fc5f500c05ed1ba18dead8395b9a23b80728ff19dc`；X5独立目录/opt/babycare-validation/hand-20261008只保存代码、合成结果和日志，无家庭媒体。O6N授权盘同阶段目录保存失败副本，公开JSON保留错误原因与版本警告。此失败未影响采集/索引服务，生产策略不变。

## 21时增量：专用ROI入口完成合成BPU调用

新增独立C++实验x5_hand_roi.cpp，在X5使用安装的hbDNN/hbSys头文件与libdnn，手模型hash保持19时一致。显式配置NV12两平面、缓存清理/失效、ROI [0,0,127,127]，调用hbDNNRoiInfer并等待任务完成；分配大小与输入契约校验，单次等待上限5秒，外部进程上限25秒，不启动ROS采集或任何新生产服务。

3次同一灰色合成输入调用均返回成功，耗时1.83880/1.12246/1.04300ms；每次输出32768对齐字节，各24种字节值，3次原始输出SHA均为`e89e0a445c834919552c179d87c908333cc3e5b4894d08c64eb680a3d5b6ce67`。这解决19时通用入口不匹配，未解码21点、未做真实手框/图片或同权重CPU对照，不能称手部识别质量通过。运行库/模型构建版本警告仍存在。

代码SHA `89131a8b348a2e3993dfc34caec770dd610e2b33c67d477d4afb1fa9aace40da`，编译二进制SHA `9374923098ab69f216c0dd6025d51e3f3719ef6ff82699840e44d704ff1802d8`。模型/输入hash沿用19时报告；头文件hash、原始输出hash与耗时见experiments/public-hand-roi-results.json。X5证据保存在/opt/babycare-validation/hand-roi-20261008，只有合成输入输出；Google Task的完整前后处理与本模型仍不能视为相同。

每日打包把hand_probe的hash函数改为算法实验内公共函数，prepare_annotations移除对录像抽查模块的导入；这是依赖拆分，不修改模型、预处理或阈值。19时报告的代码hash仍对应当时实际版本，21时仅验证新依赖可独立导入及固定资产hash一致；没有把相同控制重复算作新场景数据。全仓82项执行：80通过、2项可选ML跳过。

21时增量已同步飞书并读回：视觉子报告rev22、总方案rev202、加速器子报告rev21；19时失败历史保留。


## 2026-10-09 03时：公开双手ROI实测、21点解码与官方对照

任务BC-HAND-DECODE-20261009-0300，基准c04d8cecb41aa20a0729453e82b365c693f386bf。Claude Code 2.1.293＋阿里qwen3.8-max在隔离目录实现x5_hand_roi.cpp扩展及hand_heatmap.py；Codex独立审查、编写9项验收测试，并编译/实跑/交叉对照。生产采集、模型和设备权限均未变更。

### 固定来源与输入

使用[官方仓库固定版本](https://github.com/D-Robotics/hand_lmk_detection/tree/455abc11fb79ebdc0fb2080edb6a1945a226fb23)的config/960x544.nv12与示例手框。X5已安装文件与仓库逐字节hash一致；不下载/处理家庭媒体。NV12 960×544共783360字节，SHA256 `dcea70ccbf3b7fa82600aeb91fb101d20e40e6ccf17102a5c7383fa5a0388ab3`。示例ROI按官方偶/奇边界规整为[182,12,381,185]及[626,212,805,443]，是给定手框，未运行上游手检测器。

handLMKs.hbm仍为SHA256 `768873724ca96a1b1d1cdca4c44edb0582bc36e7e5d201ea15721bdcec8d8a9c`。实际输出valid [1,32,32,21]、aligned [1,32,32,32]、NHWC/int8、SHIFT=1、21个shift均6；每像素11个填充通道须剔除，反量化为有符号值/64。解码依照[官方解析器](https://github.com/D-Robotics/hand_lmk_detection/blob/455abc11fb79ebdc0fb2080edb6a1945a226fb23/src/hand_lmk_output_parser.cpp)的步长4粗搜索、严格递增邻域搜索和四分之一像素修正；它不保证找到全局最大值。ROI映射采用floor(right-left)/floor(bottom-top)，不是边界+1。Apache-2.0许可证与归属已保留。

### 实际结果与独立检查

| 检查 | 结果 | 限制 |
| --- | --- | --- |
| ROI1真实BPU，重复3次 | 1.90851/1.15655/1.05971ms，3份输出hash一致 | 单张公开静态图，不是三个场景或实时吞吐 |
| ROI2真实BPU，重复3次 | 1.93359/1.13671/1.04750ms，3份输出hash一致 | 不测婴儿或自动手框 |
| 原灰图模式回归3次 | 原始输出仍为e89e0a445c834919552c179d87c908333cc3e5b4894d08c64eb680a3d5b6ce67 | 不是无手分类测试；解码器不判有无手 |
| 官方已装节点反馈模式 | 同公开图/双ROI输出42点并生成公开图render；ROS仅localhost、独立domain211，feed_type=1 | 节点spin由15秒SIGINT边界停止，退出124是预设停止，不冒称自然正常退出 |
| 与独立官方数值代码对照 | 3份真实/灰图热图共63点，坐标/score最大绝对差0；另4份合成热图84点最大差约5e-12 | 官方LmksPostPro原方法编译为独立验收程序；不是CPU神经网络同权重精度对照 |
| 与已装节点日志对照 | 两个ROI全部42点，坐标/score最大绝对差0.0004375，低于0.001门槛 | 日志输出已舍入；不代替关键点人工真值 |
| Python契约 | O6N9/9（0.006秒）、X5同hash9/9（0.044秒） | 填充通道、SHIFT、负数、局部峰/并列峰、ROI映射及无效schema/buffer/ROI等合成检查 |
| 原生非法输入 | 15例均在模型加载前拒绝：6例格式/范围/文件长度，以及完整/灰图模式的全部9处空参数 | 使用不存在模型路径确认拒绝顺序，不为这些用例执行BPU |

原始输出hash：ROI1 `ac828f6c0062db1c7761f6ec2631a763aa0ecb74c0156c1a09f05bf8296f3ab6`；ROI2 `369a5b44407d3cb155ed4c6456b459ddfbab0127265a4aea1ddd0aa06c1873de`。完整公开数字结果见experiments/public-hand-decoded-results.json，不提交图片、权重或原始热图。

### 失败、范围与下一步

第一次执行只读取文件后被终止；补充精确引用路径和Edit建文件方式后，第二次仍长时间未产出，被终止。第三次使用--effort low在600秒期限前交付两份源码但未交付测试/RESULT；不能计完整任务成功。独立审查发现不存在的SDK枚举、shift指针/维数检查缺失及ROI极值问题，另一个小修复工作单由Claude Code完成；Codex提供独立测试后才验收。扩展验收发现有限极大ROI/大整数仍可溢出，新增回归先得到3失败/1异常，再由Claude补int32坐标及跨度约束，最终9项通过；另外补全部空CLI参数拒绝，避免空输出目录被拼接为根目录文件。最终原生代码重新编译并重跑上述9次BPU（早期试验另9次不作为更多场景），原始输出全部一致。哈希清单初次glob包含__pycache__目录而非零退出，改为显式文件清单后逐项比对通过；该错误不来自编译/测试。初次ROS基线启动因setup.bash不兼容shell nounset在加载前失败；去除该选项后完成有限反馈测试。所有失败保留在私有任务记录。

原生CLI本地模拟请求发现MAX_THINKING_TOKENS=2048并未变成固定预算，而是发送adaptive；--effort low会发送output_config.effort=low，但仍不能保证600秒内完成复杂任务。临时关闭thinking的模拟请求只是省略该字段，而[阿里兼容接口](https://help.aliyun.com/zh/model-studio/anthropic-api-messages)说明qwen3.8-max缺省仍开启思考，因此未把这个开关写入生产配置，也未声称已经限制云端思考预算。后续将实现/测试工作单拆小、设置独立墙钟上限；不切换模型或恢复DSH。

HBRT运行库3.15.55.0/模型构建3.15.47.0警告仍在；本轮证明固定公开输入与官方路径输出一致，不能消除版本风险、源浮点权重/校准链缺口，也不是Google MediaPipe Task的同源BPU转换。公开图热图score可大于1，不作为概率；所有输出仍subject_verified=false、semantic_quality_validated=false。下一步需要自动手框/同帧脸手关联、婴儿/成人及夜视遮挡真值、真实时序和版本一致产物。吃奶/自主玩耍/吮手指尚未启用。

设备前置检查两板capturing_unverified/indexed_unverified，monitoring_validated=false、事件未启用；03:10左右O6N1787条/两会话、X5 234条/一会话均present且元数据gap/overlap为0，分别剩余1844.9/1830.2GiB。这是当时元数据快照，不是完整内容/72小时有效覆盖。两端18:43 UTC左右的Claude健康报告与实际状态一致，automatic_actions=false。官方反馈测试后X5采集PID17934、NRestarts0保持；O6N原采集PID671073不变。03:35后置复核两板采集/索引仍持续更新，上述PID保持且NRestarts均0。

X5证据目录：/opt/babycare-validation/hand-public-20261009-0300、hand-official-20261009-0300；O6N私有工作单与独立验收在~/.local/state/babycare-claude/tasks/20261009-0300-hand-decode。未部署任何生产算法；当前源码和报告进入日批队列，飞书复用既有哭声/视觉子报告，未新建报告或PR。

代码SHA256：
- experiments/x5_hand_roi.cpp：`a31448252300de904950dd569feb0d6e8e9208352cbecfeb30c67d26c4758211`
- experiments/hand_heatmap.py：`ed827d7e031b360bc42fca6a359b54f1922f49282f7d577ef676d10a21b9e44b`
- tests/test_hand_heatmap.py：`233389cd1832fcbf55c17f814551a22a81bcb7f748de57994f4aef57cbfdfd4f`

独立native二进制：`146c7317a9f3eb54879f94a4a6c993b0472e91e4977e073d4d86241ca2300945`；已装官方节点：`ff1ebd137dea2ce2890607a25d7efe4cd80495183d9a8d5de2b988eb85d83680`。

## 2026-10-09 07至09时：自动手框→21点的双模型BPU链路

任务BC-AUTO-HAND-20261009-0715，基线cc07be5；07:15开始，后续08:57 heartbeat合并继续同一隔离任务，没有并发修改。Claude Code真实CLI实现固定公开输入验证器，Codex审查/修复交接并独立执行。复用既有手部报告，本阶段不新建重复文档。

### 条件、来源与版本

X5已有mono2d_body_detection 2.4.2-jammy.20260312.112912与hand_lmk_detection 2.4.1-jammy.20241225.040439。首次自动框采用官方多任务Faster R-CNN候选（body/head/face/hand/19点身体），不是替换既有YOLO26宝宝在场路线。两模型在BPU运行，后处理/ROS传输在CPU。官方源码固定ff30fa3c554973e1a9b22b9efbcb58d366052c29，模型及公开960×544 NV12与安装文件SHA一致；没有完整源权重/校准链，不能声称量化质量。

- body模型：bae0c2ec8c1c66d2c2ff4e51877dbe2514a5aea3fb714856897c4c696d6d0729；body程序：8c30f86a8a2ff6699ee7381ffc96aae579c4dddbb8c4815c6d16bb6cfac37eda。
- hand模型：768873724ca96a1b1d1cdca4c44edb0582bc36e7e5d201ea15721bdcec8d8a9c；hand程序：ff1ebd137dea2ce2890607a25d7efe4cd80495183d9a8d5de2b988eb85d83680。
- 唯一公开成人场景NV12：dcea70ccbf3b7fa82600aeb91fb101d20e40e6ccf17102a5c7383fa5a0388ab3，783360字节；灰图128：db61a3c23030e1038a43a06f3fc465aa1442a84f788ada8dfba442b2a3f59836。
- 最终探针：3bf6a5f4fb372cb349c648f5c817e17d27266b06afccea7d168018ac8e786a6f；独立预检测试：e60206f6f766213cbd225d2082ead6bf88fd6dd8d42122d2a1399065a41406f2。完整源码/配置/输入/程序hash及聚合见experiments/public-auto-hand-results.json。

参考：[官方多任务源码](https://github.com/D-Robotics/mono2d_body_detection/tree/ff30fa3c554973e1a9b22b9efbcb58d366052c29)、[官方手ROI归一化](https://github.com/D-Robotics/hand_lmk_detection/blob/455abc11fb79ebdc0fb2080edb6a1945a226fb23/src/hand_lmk_det_node.cpp)。编译程序与当前源码并非已证明同一构建，只将匹配模型/资源和实测行为分别记录。

### 实际输入与结果

只启动两个已安装算法节点，ROS_DOMAIN_ID=212、ROS_LOCALHOST_ONLY=1，固定私有话题。没有ros2 launch、相机、网页服务或家庭媒体。每轮输入4次同一公开静态图及3次合成灰图，逐帧核对body/hand结果的精确源时间戳；所有结果7/7齐全，两子进程均SIGINT正常exit0、未强杀。重复帧不是新场景或真实动作。

| 轮次 | 实际节奏 | 公开图4帧 | 灰图3帧 | 本轮边界 |
| --- | --- | --- | --- | --- |
| 初次链路 | 约1.02fps | 每帧自动2个手框，但只有1组21手点 | 0手框/0手点 | ROS Python逐字节赋值约0.65秒，未达3/5fps；失败限制保留 |
| 修复后请求3fps | 2.9907fps；相邻0.3340–0.3348秒 | 每帧2手框/1组21点 | 0手框/0点 | 7次body调用，4次有效手ROI调用 |
| 修复后请求5fps | 4.9794fps；相邻0.2007–0.2010秒 | 每帧2手框/1组21点 | 0手框/0点 | 7次body调用，4次有效手ROI调用 |

修复是预建array('B')消息缓冲并在填充后取时间戳，没有降画质或更换模型。最终两轮准备消息0.0004–0.0011秒；发布到两通道回复约0.023–0.158秒。官方消息的body infer为8–21ms、hand infer为1–2ms（整数毫秒，部分其他perf字段为0不能当作零耗时）。只有短时重复静态图节奏，不代表真实视频/持续队列/全天资源与时延验收。

### 已定位的限制与失败

自动ROI链路目前只通过一只手的点输出。另一手原框176×238经官方1.25扩展和奇偶对齐变为[606,180,825,477]，最大边297；已装hand节点要求最大边<255，因此4帧均在日志明确Filter roi，未进入手点推理。这与03时手工给定ROI两手成功并不矛盾；当前不得宣称自动双手关键点完整。下一步验证合规缩放/坐标还原及小手/边界案例，不直接扩大SDK限制或改生产模型。

body发布的ROI confidence均为0，源码未填该字段，不能拿它当真实零置信度或已校准概率。目标type为person不说明是宝宝；身体/脸/手框间也未证明身份归属。两模型均仍有HBRT3.15.55.0与模型构建3.15.47.0警告；精度与版本兼容风险未消除。哭声、吃奶、玩耍、手口/吮吸均未启用。

开发初稿存在rclpy导入后被None覆盖及缺依赖时没有结果文件；独立预检5项最初1通过4报错。首轮修复超时留下重复初始化，未部署；拆为机械修复后，两板各5项预检通过（O6N0.010秒/X5 0.081秒）。错误输入/哈希/尺寸/既有目录/悬空链接都不启动子进程。最终又移除了finally内return的Python3.14警告。所有失败与原始脚本保留，没有把任务返回成功当作验收。

### 设备与归档

前后O6N采集PID671073、X5 PID17934保持active/NRestarts0，采集/索引继续前进；08:59复核媒体盘余量约1841.79/1827.05GiB。两端Claude健康08:46/08:47结论generated、仅建议，与直接状态一致。monitoring_validated与事件启用仍false，未改录像、磁盘或已部署版本。每轮实验子进程均已退出。

X5证据目录/opt/babycare-validation/auto-hand-20261009-0715，初次run1与最终cadence/fps3、fps5分开；O6N工作单、结果、验收与公开数值日志留~/.local/state/babycare-claude/tasks/20261009-0715-auto-hand。源码留本地，按日汇总到算法PR #3；飞书复用总方案下既有算法子文档更新本阶段，不上传图片、权重、家庭媒体或凭据。

阶段归档已完成并回读：2026-10-09 09时将01/03/05及07至09时完整记录补入既有算法子文档XuS5drMOPoaIJZxjjCXc5ygwngd（revision30）；总方案正文、状态与入口更新至revision251，原需求相关段落revision178。报告仍位于总方案真实子文档，未重复创建。GitHub等待日批，未新建或合并PR。

## 2026-10-09 11时：超限ROI的公开输入缩放控制

任务BC-HAND-SCALE-20261009-1100，基线8aef765。Claude Code按隔离Markdown工作单修改实验探针，Codex独立写测试、复核差异并执行X5验收。此次保持两模型、SDK的16/255 ROI边界、话题、进程隔离和公开输入hash白名单不变；没有生产部署。此实验验证缩小目标能否通过既有ROI入口，不把全图降采样确定为最终产品方案。

### 输入、版本与操作

原公开成人NV12仍为960×544、783360字节，SHA256 `dcea70ccbf3b7fa82600aeb91fb101d20e40e6ccf17102a5c7383fa5a0388ab3`。body/hand模型、已装程序、MOT配置与07至09时完全相同，完整SHA清单重复记录在experiments/public-hand-scale-results.json；模型仍是TROS多任务手框与handLMKs，未替换YOLO26路线。

新增可选`--public-scale three-quarter`：Y按整数最近邻floor(dst×4/3)缩放至720×408，UV双字节在独立480×272色度格缩至360×204，U/V成对复制；画布保持960×544、128填充，内容左上角为(120,68)。灰色负例保持原始全128，不加新媒体入口。缩放后SHA256为`de4588abcca189c82f9df306705d1b636f62d1be9a25777495a47772007d1761`。默认native字节不变。

`inverse_public_point`对内容区返回((x−120)/0.75,(y−68)/0.75)，填充区和范围外返回None，不把填充夹到有效目标内；布尔、非数值、非有限及无法表示的极大数拒绝。此为连续图像坐标映射，不恢复最近邻丢失的细节或子像素信号。原尺寸的最大ROI超限问题仍存在，SDK边界没有放宽。

- 最终探针SHA256：`aa0e0c3636c833b96bec30e59f26aa30acc9014ed3b536310b7c91081a12fee0`。
- 新9项独立测试SHA256：`0e0fe4297c540a7419be8fa5676c7eaad63b0d444be00b05f7c488829e0ab325`；既有5项预检SHA256仍`e60206f6f766213cbd225d2082ead6bf88fd6dd8d42122d2a1399065a41406f2`。

### 实际结果

每轮只有4帧同一公开静态图和3帧合成灰图，独立目录、顺序运行。两通道各7/7源时间戳精确匹配；所有灰图0手框/0手点；每轮两个拥有的子进程均正常退出0、未强杀，6个PID之后已确认退出。不是新增独立场景或运动序列。

| 模式/请求 | 实测发布节奏 | 4帧公开图每帧 | Filter roi日志 | 输入预处理 |
| --- | --- | --- | --- | --- |
| native / 5fps | 4.9787fps | 2手框、1组21点 | 4次 | 原字节直通 |
| three-quarter / 5fps | 4.9745fps | 2手框、2组各21点 | 0次 | 一次0.4637秒 |
| three-quarter / 3fps | 2.9916fps | 2手框、2组各21点 | 0次 | 一次0.4626秒 |

缩放图自动框分别为(x=590,y=228,w=135,h=175)与(253,76,156,131)。每轮缩放输出共168个点经过逆映射，均有限且落在原图内容范围内；浮点坐标重新投影误差<1e-9。该检查证明坐标变换自洽，不是关键点定位精度或宝宝身份的真值对照。原尺寸84点同时回归通过。原始公开数值、每帧输出/日志哈希和映射结果在私有任务留档，公开聚合不含图片或权重。

三轮官方消息body infer为8～17ms、hand infer为1～2ms，都是整数毫秒反馈；缩放轮发布到双路回复0.020～0.067秒。**上述3/5fps为预处理一次后重复发布的短测；约0.46秒的Python逐像素缩放没有逐帧执行，不能称为含预处理的实时3～5fps。** 如果每帧执行这个纯Python变换，其单次耗时已经超过两种帧间预算。最终需要原生/硬件预处理或局部ROI缩放，再测完整输入路径；神经网络仍在BPU，不以本次CPU编排耗时否决模型。

### 独立测试、失败与限制

O6N14/14（0.182秒）、X5同hash14/14（1.619秒）：9项新增检查覆盖亮度/色度抽样、边界与填充、灰图不变、连续坐标逆映射、异常数据；另5项既有输出目录/悬空链接/错误hash/尺寸/缺输入预检。初轮13项通过，1项中的两个极大整数子用例抛OverflowError而不是ValueError；交回Claude Code精确修复后才做硬件验证。执行记录154.82秒、修复41.26秒，CLI未执行或声称测试，验收由Codex完成。

最近邻缩小改变了body检测输入且丢失手部细节，不证明缩放比原图精度更高，不证明小手、夜视或遮挡可用。本轮双手输出只确认该公开图绕开超限过滤；不得将全图0.75缩放直接设为生产默认。两模型的HBRT3.15.55.0/构建3.15.47.0警告、浮点权重和校准链缺口仍保留。吃奶、玩耍、吮吸和宝宝身份仍未启用。CIX NPU既有驱动阻塞未变化，本轮未重复空测。

### 服务、归档与下一步

11:02至11:09直接复核，两端采集/索引时间戳前进；O6N采集PID671073、X5 PID17934，均active/NRestarts0。媒体盘余量约1840.40/1825.66GiB；两端Claude最新报告generated且automatic_actions=false、advisory_only=true，和实际状态一致。事件与monitoring_validated仍false；没有改已部署版本、录像或磁盘，也没有把这些健康快照当72小时验收。

X5证据目录`/opt/babycare-validation/hand-scale-20261009-1100`含native-fps5、scaled-fps5、scaled-fps3；本地工作单/结果/独立验收位于`~/.local/state/babycare-claude/tasks/20261009-1100-hand-scale`。11时增量进入日批队列，将复用既有算法子报告XuS5drMOPoaIJZxjjCXc5ygwngd及算法PR #3；本轮没有新建报告/PR或外发媒体。

下一步应比较ROI局部缩放或原生/硬件NV12预处理与小手细节控制，再评估持续输入；先保留原图基线和上述失败边界，不反复重复这一张静态图刷验证次数。设备内容索引/缺失、事件区间、提醒与真实长时间验收继续依依赖推进。


## 2026-10-09 15时：包含每帧预处理的BPU短测

任务BC-HAND-PREPROCESS-20261009-1500，基线750ed80。解决11时纯Python缩放一次约0.46秒、重复发布未计逐帧处理的验证缺口。Claude Code在隔离副本实现同字节NumPy路径与有界逐帧控制，Codex独立测试和X5验收。两个神经网络仍在BPU，NumPy缩放、消息与后处理运行在CPU；未将CPU预处理写成NPU/BPU推理。

### 条件、版本与输入

原生参考函数和SDK/model参数保持不变，新增transform_public_nv12_numpy使用整数索引处理Y与UV成对采样，结果仍720×408内容居中在960×544画布。没有插值/色彩转换，不通过调模型提高输出数量。默认仍reference、只处理一次、7帧；显式选numpy、transform-each-frame、cycles=5才运行35帧，45秒总上限与进程退出处理不变。

X5 NumPy1.26.4、O6N2.3.5。公开成人NV12仍SHA256 `dcea70ccbf3b7fa82600aeb91fb101d20e40e6ccf17102a5c7383fa5a0388ab3`；变换后仍`de4588abcca189c82f9df306705d1b636f62d1be9a25777495a47772007d1761`；灰图仍`db61a3c23030e1038a43a06f3fc465aa1442a84f788ada8dfba442b2a3f59836`。同样的body/hand模型和程序hash逐轮记录在experiments/public-hand-preprocess-results.json，沿用前述已安装官方包，不下载/替换模型。

- 新探针SHA256：`109573fdb85ac68bf07568244715b59e41f6674aec272771d4a08254b2392aa7`。
- 新7项独立测试SHA256：`6932bde6e4d3042b34dfcaed3c2c3a0e4907c3a9eb385bed694ac099e1ec1907`。
- 既有14项预检/缩放/逆映射测试保持原hash，全部4份源码与测试X5实际回读和O6N相同。

### 独立像素与耗时控制

21项测试在O6N0.500秒、X5 4.204秒全部通过，包含原14项及新7项。随机种子20261009产生的完整NV12、结构化图案、灰图及native旁路与原实现逐字节比较；另验非法输入、输入不可变和CLI默认兼容。没有读取家庭媒体。测试耗时不是推理时延。

X5同一公开图，旧参考单次0.456101秒；NumPy首次调用含依赖导入0.452148秒，明确列作冷启动。随后50次暖缩放中位20.258ms、p95 20.881ms、最大20.931ms，所有输出逐字节等于参考。该50次不是神经网络调用，也不是50个新场景。

### 实际BPU流水线

逐帧模式在每次循环开始后都执行缩放、SHA256、array缓冲和消息构建，灰帧也执行同一缩放路径；处理预算从循环开始计，最后等待扣除上述时间。时间戳在准备完成后采集，body/hand回复须与它精确一致。pipeline_s从准备开始到两通道回复，尚未包含JSON落盘；实测发布间隔则包含准备、回复、JSON写出及等待。transform_s字段明确包含缩放与SHA256，纯缩放耗时另见前述基准。

| 轮次 | 输出/源时间戳匹配 | 实际发布fps | 公开图/灰图 | 准备耗时范围 | 准备至两回复范围 |
| --- | --- | --- | --- | --- | --- |
| 默认native回归 | 7/7两路齐全 | 2.9973 | 4帧各1手21点；3灰帧0 | 0.4～1.9ms | 20.4～156.9ms |
| 逐帧NumPy，请求5fps | 35/35两路齐全 | 4.9959 | 20帧各2手42点；15灰帧0 | 27.4～41.3ms | 47.6～89.9ms |
| 逐帧NumPy，请求3fps | 35/35两路齐全 | 2.9972 | 20帧各2手42点；15灰帧0 | 27.5～42.0ms | 48.5～90.0ms |

两轮35帧均按4公开＋3灰图重复5次，约7/11.7秒输入时段；重复静态图不是运动视频。全部77帧输入hash核对通过；两个逐帧轮次中40帧公开手点坐标/分数均与11时参考输出数值完全一致，目标track_id和时戳未混入坐标比较。各轮准备至回复的预算超限次数均0。这里补齐有限重复输入的预处理吞吐证据，不补足真实摄像头解码、网络抖动、长期资源或宝宝质量。

### 审查、设备与限制

首次交付183.06秒。Codex审查发现灰帧虽然调用变换函数，却选择native模式跳过缩放，会让35帧计时偏乐观；在上板前给出精确修复单，Claude Code100.91秒修复为所有帧均用所选scale模式。原稿留档，修复后才冻结源码并运行上述21项与硬件检查。没有放宽SDK ROI上限或改变模型、原生参考函数。

所有6个拥有的模型子进程正常exit0、未强杀，之后已确认退出。14:58至15:06复核O6N PID671073/X5 PID17934均active、NRestarts0不变；采集和索引时间戳持续前进，媒体盘余量约1838.02/1823.27GiB。Claude报告14:51:29/14:52:04为generated，仅建议、automatic_actions=false，与实际状态一致。两板事件/monitoring_validated仍false，未改生产服务或磁盘。

NumPy优化只改变计算方式，同字节保证也意味着11时的最近邻细节损失仍在；小手、遮挡/夜视和同帧脸手身份关联尚未评测。原尺寸大ROI过滤、HBRT/构建版本不一致和源权重/校准链缺口仍保留。没有验证吃奶、玩耍、手口接触或吮吸，不新增生产默认或自动停录。CIX驱动与EMEET HID限制本轮无变化，未重试破坏性操作。

X5目录`/opt/babycare-validation/hand-preprocess-20261009-1500`保留默认回归和两轮逐帧结果；工作单/RESULT/REPAIR/ACCEPTANCE与原始公开数字输出在本地同名私有任务目录。源码、聚合与文档进入日批队列，复用算法PR #3与既有飞书算法子报告XuS5drMOPoaIJZxjjCXc5ygwngd，本轮未新建PR/文档或外发媒体。下一步应转真实输入队列、ROI/身份与可见性证据，避免继续用同一静态图重复证明同一件事。
