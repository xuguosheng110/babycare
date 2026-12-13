# V-AUDIO/V-FACE-20261008：哭声与视觉辅助候选验证

飞书归档：哭声与多模态算法实测报告｜2026-10-08，已核验位于总方案真实子目录。

2026-10-08，实际执行与设备检查为北京时间07时。CPU只验证效果，本轮没有音频NPU/BPU产物、真实多模态配对或生产模型切换。录像守护保持运行。

## 范围与冻结依据

沿用YAMNet官方TFLite与标签（assets.json），模型SHA256 `4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf`；float32、16kHz单声道、15600样本窗/7680步长、原幅度诊断、[-1,1]限幅。Python3.11、tflite-runtime2.14.0、NumPy1.26.4，2线程CPU，未安装或改动系统推理依赖。

规则在推理前冻结为原有五组，均连续两窗：baby≥0.5、0.3、0.2，以及max(baby, generic crying)≥0.3、0.1。不是看过新增结果后重新寻找阈值。旧开发集16段与本轮分开报告，不合并成产品召回率。

按[ESC-50官方数据](https://github.com/karolpiczak/ESC-50/tree/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6)fold3，事先选定crying_baby与原八类负例的全部文件，共72段、360秒；8哭声、64负例，负例为cat/dog/laughing/coughing/sneezing/breathing/snoring/clock_alarm，每类8段。选取不依赖模型分数。

72段来自60份原录音；8段哭声只来自3份原录音（5/2/1段），不能视为8个独立宝宝事件。与旧开发集源录音ID无重叠，但尚未证明与YAMNet预训练集无重叠。素材无家庭视频、无成人说话/电视播放哭声专项负例，不能替代家庭场景质量验证。ESC-50按CC BY-NC仅研究评测，未用于产品训练或再分发。

源commit `33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6`；metadata SHA256 `ca660da60191a97de289983a05821c9382d852a38a2ba8428980816b68cf6246`。每个文件URL、源录音ID及SHA256在audio-holdout-assets.json；规则、选择条件在audio-holdout-protocol.json。原音频仅放O6N授权数据盘，不提交Git或飞书。

## 结果

共648个完整窗，尾部不足一窗未补零；推理器每段额外一次零输入暖机不算评测窗。全部72份报告与冻结源/模型/代码哈希核验通过；重算的baseline候选时刻与原推理函数结果72/72一致。

| 连续两窗规则 | 哭声片段触发/8 | 负例片段触发/64 |
| --- | --- | --- |
| Baby cry ≥0.5（原基线） | 8 | 0 |
| Baby cry ≥0.3 | 8 | 0 |
| Baby cry ≥0.2 | 8 | 0 |
| max(Baby cry, Crying/sobbing) ≥0.3 | 8 | 0 |
| max(Baby cry, Crying/sobbing) ≥0.1 | 8 | 3 |

以下误触发按公开类别标签统计，尚未逐段人工听审；不能排除多声源或标签遗漏。宽类别0.1新增误触发：3-112557-A-23.wav与3-112557-B-23.wav（breathing，同一原录音112557）、3-146964-A-5.wav（cat，原录音146964）。这是三个片段、两个原始来源，不当作三个独立误报场景。其最大baby分数分别0.1094、0.0195、0.1484，仅通过扩大类别并降低阈值触发。

基线首次候选相对文件开头为1.455～4.335秒，没有真实哭声起点标注，不能称为检测延迟，也不能宣称1～2秒目标达标。64个负例仅320秒且非连续监控，0触发不是全天零误报或每小时误报率验收。

## 结论与下一步

这批数据没有提供降低阈值的额外检出收益，宽类别0.1反而引入错误候选；该探索规则不进入产品。原基线保留为效果参考，旧开发集2段漏检仍未解决，不能被新增8段全触发覆盖。没有启用实时哭声事件、提醒或视觉融合。

后续优先比较可输出embedding的YAMNet小分类头或另一音频模型，并引入有效的视觉辅助；必须有冻结来源与同样本对照。电视哭声、照护者说话、弱哭及真实同步音视频/起止标注仍缺。不能给不同步视频拼音频，或仅凭张嘴/挥手就确认哭闹。此fold现已用于诊断，后续模型/阈值若参考本结果调优，须另留未触及来源/会话作最终保留集。

设备复核：O6N capturing_unverified、进度心跳前进、NRestarts=0；X5 waiting_disk/disk_uuid_not_bound、NRestarts=0，两板DSH最近结果generated/advisory_only。DSH对“通信正常”“非故障/低功耗”的扩展描述不作为已验证事实；实际只确认本地心跳、未绑定UUID和事件未启用。没有重试无变化的CIX初始化阻塞、重启服务或触碰受保护素材。

## 复现与交付

新增experiments/audio_holdout.py；下载器增加可选--manifest，原默认入口保持兼容。运行参数见experiments/README.md。结果在数据盘validation/audio-holdout-20261008/results；公开聚合见experiments/public-audio-holdout-results.json，包含模型、源码、协议和样本清单哈希及错误片段ID。仓库不包含音频、权重或家庭标注。数据准备脚本首次因括号语法错误在执行前终止，修正后才创建目录/下载；实际72段推理一次完整通过，无结果覆盖。

## V-FACE-20261008：真实视觉特征候选可运行性

北京时间09时，使用独立Python3.11.15环境安装MediaPipe 1.1.0、NumPy 2.4.6、OpenCV 5.0.0.93；没有改变YAMNet的NumPy 1.26.4环境或生产录像依赖。CPU显式指定，未测试NPU/BPU。本阶段沿用本报告飞书子文档，不另建重复报告。飞书报告已同步并读回rev8，总方案对应正文与报告入口已同步并读回rev159。

[Google Face Landmarker说明](https://developers.google.com/edge/mediapipe/solutions/vision/face_landmarker/python)的478个关键点及52个blendshape系数是几何/表情特征，不是哭声概率或婴儿身份分类器。使用官方float16版本1的face_landmarker.task，SHA256 `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`；公开对照图来自官方示例business-person.png，SHA256 `1f61cf0603cef77ffca4e24848ddf8290b5651d03b957e93b742c9ef963b5c11`。URL及用途约束见face-assets.json，不分发权重/原图。

| 实际输入/模式 | 调用次数 | 结果 | 能证明什么 |
| --- | --- | --- | --- |
| 官方公开肖像，IMAGE | 1 | 1张脸，478关键点/52系数，数值有限且系数在[0,1] | CPU依赖与模型可运行 |
| 合成640×360黑图，IMAGE | 1 | 0张脸 | 单个无脸对照，不是误报率评测 |
| 既有IPC 640×360、5秒，VIDEO、源PTS 3fps | 15 | 有脸帧0/15 | 该短片未产生可用嘴眼证据 |
| 同一短片，VIDEO、源PTS 5fps | 25 | 有脸帧0/25 | 不能把未检测到脸解释为宝宝离开或没有哭 |

合计42次同步Task调用，40个视频采样调用来自同一5秒片段；不是42个独立场景，也不是子网络forward总数。逐帧调用采用相对源PTS毫秒时间戳；预解码回放没有测量实时吞吐或端到端延迟。没有可见性/对象真值，不能断言失败由小脸、遮挡或出画引起；下一步须先在本地核对可见性，再比较主路ROI与子路，不能仅调低阈值把假脸补出来。

即使公开对照可输出jawOpen/eyeBlink，也始终标subject_verified=false、cry_pattern=unvalidated，未接入融合。未检测到脸保持unknown；强音频候选独立保留。吃奶、玩耍、吮手等事件仍未验收。

该.task实际含face_detector、face_landmarks_detector、face_blendshapes三个TFLite和geometry metadata，成员哈希已记录在public-face-results.json。整个Task包含图与跟踪编排，不能直接将“CPU能运行”当作单文件可转PU；后续逐子网络核对算子、输入输出、授权和量化链，再做同输入效果验证。CIX驱动未绑定与X5编译链缺口无变化，本轮不重复空测。

证据位于授权数据盘validation/face-landmarks-20261008：安装/运行日志、private-3fps.json、private-5fps.json、summary.json。源/采样包哈希、PTS和特征只留本地；未保存人脸网格或身份embedding，未上传家庭图像。仓库仅保存聚合统计、公开资产清单、独立环境锁定列表和运行器。运行代码face_probe.py SHA256 `b61a8b1950b0b5e5774ec07dd131550b932d4cefcab5b05b396291c5d3d1dfbf`，PTS代码SHA256 `b46ee0f1a1652afbc082ddaa78b9b1b9fb0c19bcd69c219044ab630221852f40`。聚合报告与数据盘summary逐字段一致，40个视频记录数与严格递增时间戳检查通过；运行器语法编译、diff空白检查及13个变更文本的私有值/媒体/权重排除检查通过。本轮没有修改采集/存储代码，因此未重复此前51项单元测试，也不把先前测试记为本轮结果。

设备同时复核：O6N持续capturing_unverified且心跳/进度新鲜，events未启用；X5仍waiting_disk/disk_uuid_not_bound；两端DSH结果generated，只供参考。没有更改服务、挂载或录制策略；SQLite媒体索引及真实72小时验收仍待后续实现。

## V-FACE-SUBMODELS-20261008：子网络输入与算子核对

飞书既有哭声视觉子报告已同步并读回rev10，总方案视觉候选与入口已同步并读回rev166。

北京时间11时，用既有独立ML环境tflite-runtime 2.14.0/NumPy 1.26.4，在内存中读取同一固定.task的三个TFLite；无需提取或上传家庭图像。关闭默认delegate，枚举本版运行器算子及输入输出，并实际CPU调用。该核对是转换准备，尚未运行CIX/X5编译器或加速器。

| 子网络 | 实际float32输入 | 实际输出形状 | 合成全零输入结果 |
| --- | --- | --- | --- |
| face_detector | [1,128,128,3] | [1,896,16]、[1,896,1] | 两输出数值有限 |
| face_landmarks_detector | [1,256,256,3] | [1,1,1,1434]、[1,1,1,1]、[1,1] | 三输出数值有限 |
| face_blendshapes | [1,146,2] | [52] | 调用完成但含非有限值，不能算有效特征 |

blendshape输入不是整张图或原始478×3关键点。新增分离点对照：将0～1等距292个数reshape为[1,146,2]，输出52个数均有限；这是非真实解剖点阵，不能当成有效脸或正确表情。全零点造成非有限输出说明缺失关键点不能直接补零送入该组件；不是生产新故障，也不推翻上一轮MediaPipe完整图对公开肖像的成功。具体内部原因尚未独立归因。

检测/关键点网络含DEQUANTIZE、CONV_2D、DEPTHWISE_CONV_2D、PAD、池化，关键点还含PRELU；blendshape另有MEAN/SUM、SQRT/RSQRT、DIV、STRIDED_SLICE、TRANSPOSE等。完整逐算子数量及子模型hash见experiments/public-face-submodels.json。出现这些算子不等于PU支持或不支持，必须用目标工具链验证。还需要复现146点选择、坐标归一化、ROI裁剪、跟踪/后处理，与官方Task做同输入一致性；本轮没有生成有效PU产物。

执行记录：首次命令资产目录多写一层assets而在读模型前失败，纠正为私有配置已有位置。首次子网检查3次调用发现全零点问题，保留旧结果及实际源码后增加分离点控制；最终运行4次调用（每子网全零1次＋blendshape控制1次），两轮合计7次CPU调用，不是7个场景。未用合成结果声称宝宝准确率、3～5fps吞吐或多模态召回改善，原短IPC未检出脸结论未变。

最终运行器SHA256 `728a88b788d7ac92f847c3911a1fdcb5b4a2314dc8e525dc3efb5b189841479d`，bundle SHA256 `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`。证据在授权盘validation/face-landmarks-20261008/submodels.json、submodels-with-control.json、face_submodels-first.py及运行日志；公开聚合无家庭数据。下一步仍为主路ROI可见性核对及官方Task前后处理对照；不得绕过unknown门控将非有限值或虚假嘴眼证据接入融合。

## V-FACE-ROI-20261008：主码流与固定裁剪控制

飞书既有哭声视觉子报告已更新并读回rev14，总方案当前视觉策略与入口已更新并读回rev172。

北京时间13时，使用既有连续主码流会话第一条已完成分段的前2秒，3840×2160，按源PTS抽取3fps的6帧及5fps的10帧。该来源与09时子码流短片不是同步对照，不能跨两轮比较为纯分辨率提升。此次各控制都从同一主路帧构造，保持MediaPipe 1.1.0、CPU、num_faces=1和0.5检测/在场/跟踪阈值不变，先运行同一公开肖像正对照，仍检出1张脸。

每帧六组：原尺寸全图、同帧INTER_AREA降为640×360全图、四个不重叠1920×1080象限裁剪。每组使用独立VIDEO跟踪状态；裁剪位置预先固定，不根据输出挑选，不称为已标定宝宝ROI。原图始终保留，仅比较输入策略；2秒范围用于遵守既有256MiB采样包预算，没有为CPU提速降低正式画质。

| 采样 | 原尺寸全图 | 同帧640×360 | 左上/右上/左下/右下各区 |
| --- | --- | --- | --- |
| 3fps，共6帧 | 有脸帧0/6 | 0/6 | 每区均0/6 |
| 5fps，共10帧 | 有脸帧0/10 | 0/10 | 每区均0/10 |

96次视频Task调用＋1次公开图调用，共97次；同一个2秒片段重复控制，3/5fps还有重叠帧，不能计成96个独立场景。6/6与10/10采样槽位齐全，只验证选帧，不证明连续直播吞吐/完整源流覆盖。

没有人工可见性/宝宝身份真值，结果仅表明这些输入没有产生脸部证据：不能断言宝宝不在、没有哭，不能给出漏检率，也不能确定由距离、遮挡、夜视或画面内容导致。固定象限边界本身可能切断脸，不能据此否定所有ROI策略。本轮没有获得视觉辅助召回收益，不降低阈值或启用融合；保留音频独立候选和unknown。

下一步应先获得本地可见性/目标区域标注及自然发生事件正负样例，再做标定ROI与手/姿态候选对照；避免继续把未标注房间片段的零输出当作效果评测。云端未收到任何家庭画面。PU转换、嘴眼时序/哭声配对、吃奶/玩耍/吮手质量均未验。

模型SHA256 `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`；运行脚本 `fd094f78718d32d8ba51e0fbc077d37a6a95ca5c8e82422de9acf45753f83ba5`；PTS脚本 `b46ee0f1a1652afbc082ddaa78b9b1b9fb0c19bcd69c219044ab630221852f40`。私有源/采样包哈希、帧索引、PTS和逐组输出在授权盘validation/face-roi-20261008/private-3fps.json与private-5fps.json；不保存图像、脸网格或身份embedding。仓库public-face-roi-results.json只含聚合计数、模型/代码hash和限制。没有改动生产服务或复测无变化的CIX驱动阻塞。

本轮聚合与盘上summary逐字段一致，16份采样记录数量与严格递增PTS、各组0脸核对通过；代码hash一致，相关全套测试与服务状态见同轮索引恢复报告。下一步需要可见性标注，而不是将未标注零输出推断为产品漏检或成功。

## V-VISUAL-GATE-20261008：几何质量与语义隔离

既有飞书哭声视觉报告已同步并读回rev16，总方案视觉接口及报告摘要已同步并读回rev181。

北京时间15时，针对先前全零关键点非有限及未检出脸，新增独立实验face_observation适配器。478×3点和52系数必须维度正确、有限、系数在[0,1]、关键点位于归一化画面内，并具有非退化二维范围；缺脸、多脸/输出不匹配、退化或非有限值分别返回原因，不补零成有效输入。面积1e-6只是数值退化保护，不是婴儿可见性或哭闹质量门槛，边界策略尚未场景校准。

真实运行固定公开肖像1次MediaPipe CPU：输出通过几何门控，status=geometry_available_unverified。即使jawOpen/eyeBlink可提取，subject_verified及pattern_supported仍恒为false，support_duration=0，不生成哭闹支持。缺脸合成输入返回no_face；全零478点返回degenerate_geometry；没有读新的家庭媒体或重复未标注零输出推理。

4项新增合成测试验证：有效嘴眼特征不等于宝宝/哭闹；缺失/退化/NaN/出画阻断；非法系数/多脸阻断；强音频仍独立候选。公开图特征＋合成0.25音频两窗保持no_candidate，＋合成0.7两窗保持audio_cry_candidate。这是接口安全性质，不是真实音画配对或召回改善。原7项融合契约与新4项各自保留；未修改现有融合策略阈值、未部署算法。

模型 `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`，公开图 `1f61cf0603cef77ffca4e24848ddf8290b5651d03b957e93b742c9ef963b5c11`；全零输入SHA256 `9e9e269540dde9ae9d0601144494fc1dba613540cd3ce828e5e4723c7b43f4a1`。代码SHA与完整聚合见experiments/public-visual-gate-results.json；原始执行日志及结果在授权盘validation/visual-gate-20261008。不保存/上传脸网格。最终CIX/X5模型转换、宝宝身份与有效时序证据仍待验；下一步仍为本地可见性/目标区域标注及真实配对评测。

## V-ANNOTATION-20261008：本地真值契约

飞书既有哭声视觉子报告已更新并读回rev19，总方案标注下一步已同步并读回rev188。

北京时间17时，新增来源hash/时长绑定、连续区间、宝宝身份/在场/脸可见性/ROI与7类并行事件字段；6项合成契约检查通过。3个已解码主路源文件重新校验后生成私有unknown/unreviewed模板，0已审阅、0可评分秒、0次模型调用。没有把未标注录像或没有脸的输出算作负例；同设备来源先保守归一组，跨家庭/多机来源关系仍需复核。完整字段、代码hash、测试与下一步见[本地标注契约](annotation-contract.md)。无新NPU/BPU产物、训练或事件启用。
