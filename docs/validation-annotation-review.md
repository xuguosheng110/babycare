# V-ANNOTATION-REVIEW-20261008：本地回放与修订入口

北京时间2026-10-08 23时。对应T03b/M05；这是算法验证的数据准备工具交付，真实家庭标签和事件质量均未验收。CPU仅效果验证、最终CIX NPU/X5 BPU、视觉3～5fps和音频独立候选不变。未部署新服务、未修改当前录像版本。

| 验证层 | 条件与结果 | 限制 |
| --- | --- | --- |
| 结构/流程 | 新增12项合成回归，含播放参数限制、取消、unknown、变更/越界/缺盘/写入失败、不覆盖审计修订；与旧6项契约共18通过 | 不证明人工标签正确或身份认证 |
| 全仓回归 | 94项，92通过、2项可选ML跳过，27.842秒 | 非新增硬件性能/监护质量测量 |
| 真实来源只读核对 | 已有3份模板与媒体源重新SHA256/stat核对通过，均unreviewed；未打开画面/收听或写标签 | 人工reviewed=0，可评分秒=0；三段不是此前零脸样本的自动真值 |
| 合成实盘检查 | 授权NTFS数据盘生成2秒320×240/5fps测试图＋440Hz音频；ffplay在dummy SDL视频/音频环境正常退出 | 进程/接口检查，不是实际窗口、扬声器或人工感知验收 |
| 修订写入 | 同盘实际发布一份全unknown合成修订，原模板hash不变、审计来源可读、可评分秒0 | 未做物理断电恢复；未启用评测自动导入 |

源码：experiments/review_annotations.py；契约沿用annotations.py v1。工具SHA256为3bd2ddc99e3f61d212c98623aa9e2576c1697cb0ae7e450e18beead3b72b3d52；契约b739bc65125df61a8dddf876e69361f913d9dbbf944c70d4c04a756703ed7260；测试1d840c7e136bb772ff16ca2b107875c3197403c7f084f9fcaf0af190212f8d88。合成输入hash ab9fb775c49ad98b33948166a68beb9371389f3283b8a73dbf026ff0a9ac1091。公开摘要experiments/public-annotation-review-results.json；私有检查与合成实盘产物留授权盘validation/annotation-review-20261008T2300。家庭源hash、标签或媒体不进入Git/飞书。

默认命令只读；--review须交互终端和操作者别名。按时间区间播放及逐项选择，显式SAVE才写新修订。回车保持unknown，跨区间不传播标签；来源组/分区不能随标注改动。播放前后/保存前重核UUID、源和模板，发生变化则拒绝。原模板和既有修订不覆盖，.pending不当成功修订，操作者别名只是本地审计字段。详细字段与命令见annotation-contract.md和experiments/README.md。

## 设备与算法同时复核

23:05 O6N采集active、PID671073/NRestarts0、进度心跳持续前进；索引fresh indexed_unverified，两个会话分别1/1541条present、gap/overlap均0（CSV元数据口径），content_validation_enabled=false。磁盘余量约1847.7GiB。不得把已有超过24小时的元数据时长认作24小时有效监护验收。

X5 waiting_disk/disk_uuid_not_bound、索引waiting_storage；两板DSH最近21:33/21:35生成advisory_only结论，automatic_actions=false。没有执行模型建议修改生产、重启录像、重载驱动或删除素材。

算法readiness和accelerator记录已复核：YOLO26 s/m的X5运行证据保留，源权重/真实校准链仍未闭合；CIX驱动绑定阻塞未变；TROS手ROI上轮3次合成BPU成功不等于真实手点质量。此次没有新模型、数据训练或PU调用，不重复无变化阻塞。新增步骤是实现可追溯人工标签入口，为宝宝/成人、可见性、手嘴关系及配对哭声的后续回放提供工具，不冒充已获得真值。

下一步：实际本地人工回放核对并选择冻结修订；补帧级/ROI交互和双人分歧处理；并行继续X5手部ROI热图解码及公开真实图、持续内容校验队列。模型/策略仍未启用；此轮代码留本地累计，后续日汇总复用算法PR #3与设备PR #4，不新增PR。
