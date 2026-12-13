# 本地场景标注契约 v1

2026-10-08 23时更新：已实现数据契约、校验器及本地终端回放标注入口；仍无完成的家庭场景人工真值、Web标注界面或事件质量结果。本轮不是训练或模型部署；CPU仅验证效果、最终CIX NPU/X5 BPU的路线不变。

## 范围与使用

`experiments/annotations.py`定义源文件SHA256、时长、来源组SHA256、分区、复核状态与连续时间区间。时间单位为源文件相对秒，第一帧展示时间为0，不换算成未经校准的墙钟。区间必须完整覆盖文件时长且不重叠；不同事件可在同一个区间同时为positive。未审阅模板和审阅后unknown均不算负例，不进入准确率分母。

每段明确记录：

| 字段 | 允许值与意义 |
| --- | --- |
| subject | baby / adult / ambiguous / unknown；不从通用person输出推断宝宝 |
| presence | present / absent / unknown；这是标注，不自动控制录像 |
| face_visibility | clear / partial / occluded / out_of_frame / unknown |
| baby_roi_xyxy | 可空；非空须为归一化有序框，且subject=baby、presence=present |
| events | cry、bottle_feeding、breastfeeding、independent_play、hand_near_mouth、finger_sucking、caregiver_interaction；每项都要填positive / negative / unknown |

“手靠近嘴”不能自动变为“吮手指”。哭声可听到但宝宝画面不可见，音频事件与视觉可见性独立填写。母乳仅本地人工确认。缺少维度、漏区间、非有限时间、错误源hash/时长、重复样本或同来源组跨development/validation/test均拒绝。当前校验器验证结构与分组声明，不能自动证明标签正确或来源组真实独立；终端入口已记录操作者别名与修订来源；Web界面、帧级定位、审阅真实性和修订选择仍待验证。

准备模板：

```bash
python3 -m experiments.prepare_annotations --capture-config /etc/babycare/capture.json \
  --audit /media/DATA/babycare/validation/decode/private-report.json \
  --output-dir /media/DATA/babycare/validation/annotations-new
```

仅接受授权盘内的已解码样本，逐文件重算hash并核对stat，输出目录须不存在。模板全为unknown/unreviewed，分区unassigned。private-sources.json只在本地把模板序号映射到视频。编辑时先本地回放核对，再填区间与review_status；不得只把状态改成reviewed就算完成事件验收。

Python入口`validate(record, expected_sha256, expected_duration_s)`校验与实物来源绑定；`validate_dataset(records)`校验重复和分组，返回每类positive/negative/unknown秒数及可评分秒数。正式评测须先重算源hash；不能只校验JSON格式。准备器保守地将同一设备全部会话归一组；来自同一家庭或同一事件的其他设备/裁剪仍需人工合并来源组，不凭不同文件名划分训练测试集。

## 本轮证据与限制

3个已解码主码流源文件重新hash一致，生成3份私有模板；reviewed=0、scored_seconds=0、models_run=0。家庭媒体、模板、源文件hash及来源映射只保存在O6N授权盘validation/annotations-20261008，不上传飞书/Git。

新增6项契约测试覆盖unknown与负例区分、并存事件、连续区间/非法时间、来源绑定与缺维度、ROI约束、重复及同源分区泄漏。全套78项中76通过、2项可选ML跳过；本轮没有训练、修改模型/阈值、PU推理或真实事件召回率结论。

代码hash：annotations.py `b739bc65125df61a8dddf876e69361f913d9dbbf944c70d4c04a756703ed7260`；prepare_annotations.py `ae2093dd03573024998afe0ea1787218a80d96eb6f2a5322c5cc520d0c4c11c9`。公开证据：experiments/public-annotation-results.json。

本地终端回放标注入口已提供；下一步完成实际人工审阅，核对宝宝位置、脸部可见性与事件边界，再按实际可见区域做ROI回放和配对音视频消融；没有标注时不继续把“零脸输出”累积为质量证据。已有BPU源链、CIX驱动阻塞保持原记录，不做重复空测。


## 本地回放与修订入口（2026-10-08 23时）

`experiments.review_annotations`默认只做来源完整性检查，不写标签。使用与prepare_annotations相同的capture配置和批次目录：

```bash
python3 -m experiments.review_annotations --capture-config /etc/babycare/capture.json \
  --batch-dir /media/DATA/babycare/validation/annotations-new --index 0
python3 -m experiments.review_annotations --capture-config /etc/babycare/capture.json \
  --batch-dir /media/DATA/babycare/validation/annotations-new --index 0 \
  --review --reviewer local-operator
```

交互模式要求真实终端；ffplay需要本机图形/音频环境。每段输入结束秒数，选择本地播放，再填写各维度；回车一律unknown，不沿用上一段标签。只有主体baby且在场present才能填归一化宝宝框。最后核对区间并输入SAVE才保存；取消或Ctrl-C不保存未确认标签。播放采用原片、限制两线程/区间时长，协议仅file/pipe；不是逐帧编辑器，也没有在线服务。

保存时核对授权UUID、盘余量、源文件SHA256/stat、批次模板和映射hash；源变化、缺盘、越界/重定向路径或非法分组/区间拒绝。不能在本入口修改源hash、时长、来源组或分区。新修订在同批次reviews目录，带UTC时间、操作者别名、工具与原模板hash；不覆盖模板或其他修订，不自动设为训练/评测真值。操作者别名是本地审计字段，不是身份认证；需要后续复核人与版本选择流程。写入故障未发布的.pending文件不纳入完整修订，尚未做物理断电持久性验收。

12项新增测试通过：只读检查、不可覆盖修订、来源/映射/模板变更、外部与符号链接路径、缺盘、非法元数据/区间、发布写失败、受限播放、默认unknown/取消、连续分段不传播标签。另在实际授权NTFS盘上生成2秒合成画面/音频，headless SDL ffplay进程成功，并实际写入全unknown的合成修订；这是命令与文件系统兼容检查，不是人工观看/收听或准确率结果。

3份既有家庭模板及源文件重新hash通过，未打开家庭画面、未写真实标签；人工reviewed=0、可评分秒=0。没有新增模型/PU调用或更改生产策略。范围与代码/合成源hash见experiments/public-annotation-review-results.json；现场细节见validation-annotation-review.md。
