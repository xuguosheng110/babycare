# babycare 整体方案说明（2026-10-30）

> 合并自《算法 v2 方案》与《人脸插件 + 配置面板方案》，并写入 10-30 已定事项。代码：`dev/v1-w1`，硬件：RDK X5（babycare-company，192.168.1.100）。

## 1. 目标与范围
- 用一块 RDK X5 开发板完成婴儿看护：录像/快照、睡眠与作息统计、哭声与安全告警。
- 围绕宝宝的“吃、睡、拉、离开”分别记录时长、次数和每日占比；所有判断都基于时间窗和多帧，单帧不下结论。
- 只在局域网使用，不做公网或远程访问。尽量只用开发板，不占用服务器。

## 2. 已定决策
| 项 | 决定 |
|---|---|
| 部署形态 | 以开发板为主，不依赖 3070/ECS；只在局域网，不用 Tailscale/ZeroTier/FRP |
| 配置面板 | 新开服务 `babycare-panel`，端口 8090；portal（8088）保持只读 |
| feedback 8099 | 局域网直接使用，不加鉴权 |
| 人脸数据 | 只存在板子本地，不上云；宝宝也录入人脸模板（辅助用，每月更新） |
| 云端复核 | 阿里云 VLM，预算 100 元/天；上传前默认给大人的脸打码 |
| 姿态模型 | yolov8s-pose（BPU） |
| 阈值标定 | 暂不找同事做人脸阈值标定 |
| 摄像头 | 家里倾向用 IPC 替代 USB PIXY；家庭环境单独评估 |
| PIXY 追踪 | 默认开启，开机、重连时恢复，每 10 min 校验一次 |
| 约束 | 不外放哭声；不重做拍手标定；主采集可回滚；保留 cam-service；部署需用户确认 |

## 3. 系统架构
| 服务 | 端口/形态 | 作用 |
|---|---|---|
| babycare-go2rtc | 127.0.0.1:1984 | 视频源 `pixy`（MJPEG 1280×720@30），抓帧 `/api/frame.jpeg?src=pixy` |
| babycare-gate | 进程 | 检测、跟踪、姿态、门控状态机（ACTIVE/STILL/EMPTY）、sleep FSM v2、录像/快照 |
| babycare-audio | 进程 | YAMNet 哭声，k-of-n 规则 |
| babycare-portal | 8088（只读，网段白名单） | 回看、统计 |
| babycare-feedback | 0.0.0.0:8099 | 误报/漏报/改标签 |
| babycare-panel（规划） | 8090 | 配置、人脸录入 |
| babycare-pixy-tracking | oneshot + 10 min timer | 开启并校验 PIXY 自动追踪 |

数据流：摄像头 → go2rtc → gate（感知 → 跟踪 → 角色 → 事件）→ SQLite（`babycare.sqlite`）+ 剪辑/快照（`/mnt/babycare-data/babycare/gate-clips/`）→ portal/日报；关键时点抽帧 → 打码 → 阿里云 VLM → 回写确认状态。门控：只在 ACTIVE 录剪辑；STILL/EMPTY 每 600 s 一张快照。

## 4. 业务逻辑
### 4.1 事件
| 事件 | 进入 | 退出 | 信号 | 可信度 | 人工 |
|---|---|---|---|---|---|
| 无人 NO_PERSON | 无可信人轨迹 ≥60 s | 可信人 ≥2 s | 跟踪层 | H | 否 |
| 大人在场 ADULT | 大人轨迹 ≥3 s | 消失 ≥30 s | 角色层 | M（人脸插件开启后 H） | 否 |
| 在床 IN_BED | 宝宝中心在床 ROI 帧占比 ≥80%/30 s | <20% 持续 30 s | ROI + 角色 | M | ROI 标定一次 |
| 离开 AWAY | 不在床 ROI ≥60 s（区分有大人“抱走”和无大人“未见”） | 回床 ≥30 s | 同上 | M | 可改 |
| 醒着 AWAKE | 在床且关键点运动或哭 ≥30 s | 满足睡眠条件 | 姿态 + 音频 | M | 否 |
| 睡眠 ASLEEP | 在床 + 躺姿 + 低运动 + 无哭，持续 600 s（新生儿 300 s） | 显著运动/哭 ≥30 s 或离床 | 姿态 + 音频 | M→H（VLM 抽检） | 前两周抽检 |
| 哭闹 CRY | 10 s 窗内哭声占比 ≥60% | 静音 ≥30 s | 音频 + 画面有宝宝 | 标定前 L | 需真实哭声 |
| 喂奶 FEEDING（候选） | 大人与宝宝重叠/怀抱 ≥3 min | 分离 ≥2 min | 角色 + 姿态 + VLM | L→M | 需确认 |
| 换尿布（候选） | 宝宝平躺、大人俯身、手在髋部 1–5 min | 大人离开 | 姿态 + VLM | L | 打点为主 |
| 大/小便 | 视觉无法判断 | — | — | — | 只能打点 |
| 趴睡/口鼻遮挡 | 俯卧或鼻/眼关键点不可见 ≥20 s | 恢复 ≥10 s | 姿态 + VLM 复核 | M | 告警需复核 |

视觉做不到的：大小便、奶量、被遮挡时是否在吃、夜间低照度喂奶。补法：portal/手机一键打点（喂奶开始/结束、换尿布尿/便、奶量）；系统推测的候选事件推送确认，确认结果进统计并作为训练标签。

### 4.2 统计
- 区间表聚合出每日：睡眠、清醒、离开、喂奶时长和次数，换尿布、大便次数，最长睡眠，小睡次数，各状态占比（合计 100%）。每天 00:05 聚合，可重算。
- 表：`events`（点事件/候选，source=rule|vlm|manual，status=auto|pending|confirmed|rejected）、`intervals`（状态扩展到 ASLEEP/AWAKE/AWAY/FEEDING/ADULT/NO_PERSON/CRY）、`daily_stats`、`feedback`、`role_events`。
- 接口：`POST /api/events`、`POST /api/feedback`、`GET /api/daily?date=`。

### 4.3 成长阶段
| 阶段 | 依据 | 参数 |
|---|---|---|
| 0–3 月 | 每 24 h 喂 8–12 次（AAP）；6 月内纯母乳（WHO）；回应式喂养（中国 2022 指南） | 喂奶间隔窗 1.5–4 h；睡眠阈值 300 s；夜间以打点为主 |
| 会翻身（约 4–6 月） | AAP 安全睡眠：1 岁内仰睡 | 开启趴睡/口鼻遮挡告警（复核后推送），窗口 20 s |
| 4–12 月 | 每天睡 12–16 h（AASM，Paruthi 2016） | 日报参考区间，只提示 |
| 会爬/会站（8–12 月起） | 跌落风险上升 | 髋部高于床 ROI 上沿 ≥3 s 告警 |

阶段在面板手动切换（默认按出生日期推算），不自动切换。阈值除引用数字外都是工程初值，用数据调。

## 5. 算法分层与复核
| 层 | 作用 | 实现 |
|---|---|---|
| 感知 | 原始信号 | YOLO26M person（BPU）；yolov8s-pose（BPU，约 14 ms）；帧差 + 亮度；YAMNet 哭声；人脸插件（可选） |
| 跟踪/去误检 | 把框变成可信的人 | IoU/中心点轨迹；框 5 min 不变且无关键点 → 背景 6 h；10 s 内 ≥50% 帧有头 + 肩才算人，确认后静止也保持；低照度先降噪，动作阈值按噪声底自适应（`noise_k=3`）；ACTIVE ≥20 min 且位移 <10% 框对角线 → 降为 STILL 并记警告 |
| 角色 | 宝宝/大人 | 框高与床 ROI 的比例、骨架长度、是否在 ROI 内、站姿、人脸 |
| 事件 | 业务状态 | 睡眠/在场/喂奶候选/哭闹并行 FSM，全部用时间窗 |
| 复核 | 防误报 | 告警和统计事件的关键时点抽 3–5 帧送阿里云 VLM（大人脸先打码），与规则一致才确认，否则待人工；VLM 失败回退为人工；100 元/天封顶 |
| 统计 | 日报 | 区间聚合 |

配置：`/etc/babycare/perception.json`（含 `frame_url`）；文件缺失或 disabled 时行为回到 v1。

## 6. 人脸插件与 8090 面板
### 6.1 人脸插件 `babycare/plugins/faceid/`（默认关闭，代码已完成，未部署）
- 特征：`faceID.hbm`（Apache-2.0，D-Robotics/faceid @1d2dee1，sha256 aa3ab32…）。它是 resizer 模型，`pyeasy_dnn.forward` 跑不了，只能 `hbDNNRoiInfer`，所以用 C 小库 `native/faceid_roi.cc` + ctypes：N 张对齐后的 112×112 脸拼成一张图，一次提交 N 个 ROI。实测单脸 5.4 ms（含预处理），4 脸 15 ms，8 脸 29 ms。
- 检测：TROS multitask 模型的 RPP 输出在 Python 下解不出来，改用 YuNet（OpenCV FaceDetectorYN，MIT，230 KB，sha256 8f2383e…），CPU 上只在人框上半部分跑，固定 320×320 输入，单人约 37 ms。输出 5 点，用于 ArcFace 模板仿射对齐。
- 质量：短边 ≥40 px、清晰度（Laplacian 方差 ≥60）、正脸度（鼻尖偏离双眼中线 ≤0.35 眼距）、亮度 40–220，综合分 0–1，≥0.5 才用。
- 比对：每人多模板，top1 ≥0.70 且与第二名差 ≥0.03。公开照片验证：同一人 0.75–0.99，不同人 ≤0.15。
- 投票：每秒最多 1 次，只在 gate 有可信人框时跑；10 s 窗内同一身份 ≥3 次才锁定 30 s。事件写 `role_events`：`known_adult / baby / stranger / unknown_noface`，保留 24 h。人脸只作加分证据，不决定"有没有人"。
- 库：sqlite `/var/lib/babycare/faceid/faces.db`（目录 0700、文件 0600，属主 babycare）；表 persons / templates（特征 + 112 px 缩略图）/ role_events / panel_audit。角色：baby（宝宝）、parent（家长）、adult（其他成人：老人、保姆…）。宝宝最新模板超过 30 天，面板提示更新。录入必须勾选同意，可删单张模板、删人、一键清空。
- 隐私：数据只在板上。`privacy.blur_for_cloud(img, faces, roles)` 把非宝宝的脸打马赛克，供 P4 阿里云复核用。
- 开关：`/etc/babycare/faceid.json`，缺失或 `enabled=false` 时 gate 不 import 插件，行为与现在一致；加载失败只记日志。
- 开销（板上实测，1 fps、单人宽框）：插件每次 34 ms，约单核 3–4%；BPU 占用 15–17%，与基线一致（faceID 每秒约 5 ms，可忽略）。

### 6.2 babycare-panel（8090，代码已完成，未部署）
| 模块 | 内容 |
|---|---|
| 形态 | Python 标准库 `http.server` + 单页 HTML，无新依赖、无 Docker；只绑 192.168.1.100，并拒绝非私网来源 IP |
| 登录 | 管理员密码，首次启动随机生成到 `/etc/babycare/panel.secret`（0600）；HttpOnly + SameSite=Strict cookie，写操作校验 CSRF 头，5 分钟内失败 5 次锁定 |
| 人员与人脸 | 新增（需勾选同意）、删除、上传照片录入（取最大的一张脸，回显质量分和不合格原因）、模板缩略图、宝宝模板过期提示 |
| 实时采集 | 从 go2rtc 抓帧（不占设备），预览框和质量分；采集 N 秒，自动挑最多 10 张合格且互不重复（余弦 <0.97）的模板 |
| 参数 | perception / sleep / faceid 三个 JSON；保存前类型校验，先备份到 `/var/lib/babycare/panel/backups/`，可选任一备份一键回滚 |
| 床 ROI | 实时帧上拖框，写 sleep.json 的 `sleep_roi`（归一化矩形，与 sleep FSM 现有格式一致） |
| 摄像头源 | 显示当前 pixy 源（密码打码）；RTSP 测试用 ffprobe/ffmpeg 直连并回显一帧，不动 go2rtc；“生成待应用配置”只写 pending |
| 二次确认 | 参数保存、回滚、改摄像头源都只生成“待应用”项（重启 gate 或 go2rtc），需在面板输入 APPLY 才执行；改源时先备份 go2rtc.yaml |
| 审计 | 所有写操作记 `panel_audit`，面板可查 |

## 7. 当前状态（10-30）
| 项 | commit | 状态 |
|---|---|---|
| sleep FSM v2：需人证据 + 睡眠 ROI 才判 ASLEEP | 4ac75f0 | 已部署 |
| P1 去误检：跟踪 + 静态背景、pose 校验、低照度自适应阈值、20 min 兜底 | 865c5ac | 10-30 11:25 部署；回放夜间假 ACTIVE 0 s，白天召回 58/61；上线后白天 ACTIVE 均为短段，静态目标已背景化；gate CPU 约单核 40%，BPU 15–31%；夜间效果待今晚验证 |
| PIXY 追踪 10 min 校验 timer | 1abe53b | 15:36 部署，关闭时自动重开并记 `WARNING tracking was off` |
| 人脸插件（默认关闭）+ gate 钩子 | 7e8b079、f606f10 | 板上测试通过，未部署 |
| 8090 面板 | b1a291b | 板上临时实例自测通过，未部署 |
| 部署脚本与模型清单 | dc2d925 | `deploy/deploy-p2-faceid-panel.sh`，待批准 |

## 8. 后续阶段
| 阶段 | 内容 | 验收 | 估时 |
|---|---|---|---|
| P2 角色 + 床 ROI | 固定机位、标定 sleep_roi，区分宝宝/大人，AWAY/ADULT/IN_BED | 玩偶 + 真人演练，切换延迟符合时间窗 | 2 天 + 摆位 |
| P3 打点 + 统计 | 一键打点、events/feedback/daily_stats、日报页 | 占比合计 100% | 2–3 天 |
| P4 VLM 复核 | 阿里云抽帧复核 + 大人脸打码 | 误报率下降，≤100 元/天 | 2 天 |
| P5 阶段化告警 | 趴睡/遮挡/爬出告警 + 阶段开关 | 玩偶测试 20 s 内告警，单帧不触发 | 2 天 |
| P6 人脸插件上线 | 部署后开 enabled，录入家人和宝宝，按机位调质量阈值 | 家人识别可用，陌生人不误认 | 部署后观察 1 天 |
| 哭声标定（并行） | 公开数据集 + 出生后真实录音，离线不外放 | 办公室误报 <1 次/天 | 1–2 天 |

## 9. 待办与风险
| 项 | 说明 |
|---|---|
| 夜间验证 | P1 今晚熄灯后的实际效果待确认 |
| 漏检 | 剪辑 act-1793253675-246 未判为 ACTIVE，疑似 `noise_k=3` 过度扣噪，需调参 |
| 许可 | yolov8s-pose 权重为 AGPL，对外分发前需评估或替换 |
| 日志量 | gate 每秒几十行 `[BPU_PLAT]dyn debug already started`，需屏蔽 |
| 家庭机位/IPC | 待用户提供床方向照片（白天/熄灯）和 IPC 型号或 RTSP 地址；机位要对准小床，兼顾门口和大人正脸 |
| 人脸准确率 | 当前视角拍不到正脸，识别准确率尚未验证，需在家庭机位上验证 |
| 人脸机位 | 公司 PIXY 机位偏低朝上，实测 40 帧都检到脸但全是侧脸（偏转 0.6–1.25），无一合格。家用 IPC 要兼顾门口正脸 |
| 人脸检测 | YuNet 跑在 CPU（单人约 37 ms/次）；如需更省可换 BPU 检测模型，需要自己转模型 |
| gate 端到端 | 插件在 gate 进程里的端到端运行尚未实测（部署开启后观察日志 `faceid enabled=True` 与 role_events） |
