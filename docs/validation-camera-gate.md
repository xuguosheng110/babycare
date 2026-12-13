# 相机稳定与ROI哭声融合门控验收

2026-10-09 01:04–01:13（北京时间），任务BC-CAMERA-GATE-20261009-0100。对应既有EMEET PIXY镜头移动不得误作行为证据的要求；只验收实验融合契约，未控制摄像头或启用生产事件。

## 执行与版本

Claude Code 2.1.293通过阿里qwen3.8-max在隔离源码副本执行，仅Read/Edit文件工具，12轮后返回success、is_error=false。基准commit为31fa4a30391ddd2d4fe28f79cfb63638f2966697；仅批准experiments/cry_fusion.py与tests/test_cry_fusion.py两项源码修改。Claude明确未运行测试；Codex独立审查diff、执行下面验收并编写记录。工作单、RESULT、ACCEPTANCE、原始测试输出保存在本机私有任务目录，不发布完整模型会话。

实验策略从cry-fusion-experimental-v0.1升级至v0.2。VisualEvidence增加默认None的camera_stable、roi_valid，必须严格为True才允许视觉辅助。False、None、字段缺省、数字或字符串伪真值不提供支持。强音频路径与阈值不变；视觉失效清零视听连续窗口，恢复后仍需两个新支持窗口。

两个字段由上游提供，须覆盖整个support_duration_s区间，而非仅最后一帧。当前模块不检测相机运动、不校准ROI、不验证宝宝身份。现有几何适配器不提供这些证据，默认拒绝视觉融合；不能为通过接口而硬编码True。

## 实际检查

| 检查 | 条件 | 结果 |
| --- | --- | --- |
| 同输入前后对照 | 合成音频0.25，时间0.975/1.455秒；合成视觉对象/模式/质量均有效、持续0.8秒，但无相机/ROI元数据 | v0.1第二窗为av_cry_candidate；v0.2为no_candidate、visual_usable=false、av_windows=0 |
| O6N CPU契约 | Python unittest；14项融合＋4项既有几何门控，隔离副本 | 18/18通过，0.004秒 |
| X5 CPU契约 | 同四个源码/测试文件，传输后SHA256一致；独立/tmp任务目录 | 18/18通过，0.031秒 |
| 动态中断/恢复 | 合成运动或失效ROI插入连续弱音频 | 中断清零；恢复一窗不触发、两窗可产生实验视听候选 |
| 缺失与独立音频 | 相机无效、ROI未知、缺音频；另测两窗强音频 | 缺音频＋坏视觉为unknown；强音频仍产生audio_cry_candidate |
| 生产采集复核 | 01:04前置与01:12后置systemd状态 | O6N PID671073、X5 PID17934，均active、NRestarts=0；未修改运行版本 |

合成fixture SHA256：821ab16c3b7fe88be8218087c3b30bde8ba5168fc92a6e3b73211dd96e47e796。输入定义为times=[0.975,1.455]、audio_score=0.25、visual_support_duration=0.8、synthetic_only=true；完整前后JSON留在本地任务目录。没有使用模型权重或真实媒体，因此模型哈希不适用，不报告模型召回或延迟。

## 设备与算法复核的边界

两板采集及索引仍为capturing_unverified/indexed_unverified。O6N后置状态更新至17:12:17/17:12:13 UTC；monitoring_validated=false，event_detection_enabled=false。两端Claude健康报告来自16:41 UTC左右，automatic_actions=false；只报告采集时间戳推进、未验证监护等事实，与实际状态一致。索引oneshot在两次调用间inactive为正常状态。

本轮未执行新的NPU/BPU神经网络推理；X5公开YOLO/短IPC推理的既有通过与量化溯源缺口保持，O6N驱动未绑定。未重复无变化的硬件失败测试。哭声旧漏检、真实配对数据、吃奶/玩耍/吮手指质量尚未解决；本轮门控回归不代替这些验收，也不证明USB自动跟随、正确离开/返回或72小时监护。

## 下一步与发布

先完成相机控制只读探测/协议适配与HID权限验证，再实现覆盖整段支持窗口的稳定性与ROI证据。镜头移动期间运动归档和在场判断还需独立保护；此融合门控不能替代这些模块。取得真实目标/可见性标注后做配对回放、影子验证，达标才启用；当前生产未改变，无服务回滚操作。

本轮为既有策略的小步实现：本地保存验收，算法源码归入既有PR #3的下一次日批；跨模块状态文档依发布映射处理。飞书总方案/阶段子报告按日或完整阶段同步；2026-10-09 09时已将本完整报告归入既有算法子文档revision30并回读，总方案相关正文/入口revision251，不新建PR或报告子文档。

## 文件SHA256

- experiments/cry_fusion.py：`512f4caa06902a6b6d6f3ae28c3142d2aa7eb1c42f3109179943e83066c54017`
- experiments/visual_quality.py：`914e60f8637cfb74863f43c38ce68376d3b92d9fa36429e4e4097e89014d0cb9`
- tests/test_cry_fusion.py：`a9a265719103e6b230e5d7c08b7a24b659f2532011ce28673e996bfc38a23ba6`
- tests/test_visual_quality.py：`98f0b0c155432cb8abe3dc2134de70b7a3bd0dbc1c00eca0ccf0769e74697651`
