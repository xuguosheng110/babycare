# D-20261009-02 X5并行架构与接入验收

用户要求音频、视觉常驻并行独立候选；X5为唯一开发主线，固定YOLO26M，O6N开发暂停且保留既有录像，验证期全存不删。基准617f5e5621518ee206167684f56c538867146bd8。

## 实际执行与独立检查
- 真实Claude Code 2.1.293通过既有智谱密钥使用glm-5.3，官方端点https://open.bigmodel.cn/api/anthropic；API文本、X5 CLI文本通过。GLM代码/文档任务311.11秒，明确修订任务26.71秒；Codex审查发现当前表格仍有旧主节点/模型措辞，修正后才合入。任务/RESULT/ACCEPTANCE保存在私有状态目录，不含家庭媒体。
- experiments/parallel_candidates.py提供纯候选路由，不是推理模型或实时调度器。音频与视觉相互独立、可同时产生候选；镜头不稳定或视觉无效禁止输出视觉离开；缺音频不阻断有效视觉；所有128种布尔/转换组合均保留record_full=true、delete_allowed=false。
- Codex独立9项新测试，本机9/9、X5 Python3.10.12 9/9（0.006秒）；完整218项，216通过、2个可选ML跳过（28.202秒）。未在本轮宣称新GitHub CI或生产集成通过。
- 路由源码SHA256 `d68e425722256d4d0ea29242d98707e219a8f917f19e6c9440c61d6f8dd87c86`；测试SHA256 `ea3e759783aca4d8882f903ab4b3c036fa1a655fff0860e05664447b538facaf`。

## X5 USB实际接入
- lsusb确认EMEET PIXY 328f:00c0，V4L2 video0/1，ALSA card1；USB已从O6N侧转到X5，视频能力枚举含MJPEG 1080p30/60及4K30。video1不按第二视频流使用。
- 首次录制失败：ALSA默认请求双声道，设备仅支持S16_LE、48000Hz、单声道。失败未记作采集成功。
- 指定单声道后X5本地有界录制8.032秒、1920×1080 MJPEG＋48000Hz单声道PCM，大小52980778字节；FFmpeg采集exit0、X5本机全段音视频解码exit0。原片仅留X5绑定2TB盘，不上传飞书/模型供应商/Git。
- 该结果只证明有限USB音视频采集，不证明低码率长时编码、USB双支路并行、夜视、云台身份锁定或72小时。MJPEG大码率仅兼容验证，正式录像需X5硬编码评测；IPC主码流继续原编码保存。

## EMEET落地方案与未通过项
厂商支持内置云台/手势；Linux作者实现区分UVC pan/tilt/zoom与私有HID跟随。采用最小跟随设置＋回读适配，不运行通话结束自动隐私/音频降噪守护，不刷固件。当前只做能力识别，未下发跟随指令；下一步固定协议版本、读当前状态、隔离有界控制与回读，再验证移动时unknown保护。跟随人脸不能证明宝宝身份。

来源：[EMEET官方支持](https://emeet.com/pages/emeet-pixy-support)、[Linux作者实现](https://github.com/LarsArtmann/emeet-pixyd)、[HID作者记录](https://gist.github.com/rm1138/ef132c3a39f3c1effabf6354e2eca965)、[智谱Claude Code官方接入](https://docs.bigmodel.cn/cn/coding-plan/tool/claude)。

## 文档与下一步
既有飞书方案与需求正文已按D-02修改；新三路并行时序图置于原架构位置，旧哭声局部图移至明确标注的历史图归档。每日Markdown必须同日同步飞书。自动化已改为X5/YOLO26M/GLM5.3，不继续O6N/CIX开发或S对照。下一步真实IPC源时钟/流世代unknown边界、X5并行影子推理、USB编码扇出和跟随回读；真实事件质量、云复核、通知/界面/每日视频、72小时仍待验收。
