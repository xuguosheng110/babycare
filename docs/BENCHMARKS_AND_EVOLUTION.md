# 🧠 Babycare 算法演进、RDK X5 真机评测与模型仓校验档案

> 本文档作为主 [`README.md`](../README.md) 的工程研发子模块，集中沉淀 **V3 → V6 → V7 → V7.1 → V8** 的全部算法演进历程、RDK X5 实体 BPU (`bayes-e`) 真机评测数据、`YOLO11m` vs `YOLO26m` INT8 量化深度对比、18 项系统可靠性加固清单，以及百度网盘模型仓的完整 64 位 SHA256 校验码。

---

## 1. 感知架构演进：为什么淘汰旧版 `DOSOD` 并采用异构双 YOLO 架构？

Babycare 的道具与人体感知经历了 6 轮真实硬件闭环迭代：

| 阶段 | 人体主引擎 (3 fps 常驻) | 道具辅助引擎 (按需触发) | 核心突破与暴露出的局限 |
| :--- | :--- | :--- | :--- |
| **V1–V2 (`v2.1.0`)** | `YOLOv8s-Pose` | 官方 `DOSOD-S`（开放词汇，29.5ms） | 零训练快速跑通奶瓶/纸尿裤探测；但开放词汇对 **白盖/玻璃奶瓶（如贝亲）召回偏低**，且常把水杯/保温杯误报为奶瓶、纸尿裤误报高。 |
| **V3–V4** | `YOLOv8s-Pose` | 自训 28 类 `YOLO11s` 6-head BPU | 首次打通自训 6-head BPU 原生推理（脱离 ONNX Runtime），建立 **8 项硬门控真机验收框架 (`accept_bpu_model.py`)**。 |
| **V6** | `YOLOv8s-Pose` | 自训 36 类 `YOLO11s`（15.9ms） | 扩充至 **36 类**（含 15 类常见家居竞争类与 `thermos`/`tissue box` 显式硬负类）+ `max-percentile=0.99995` PTQ；空椅误报归零，但 `48px` 极小奶瓶仅 31.6%。 |
| **V7** | **`YOLO26m-Pose`**（49.7ms） | `V7-YOLO11m` vs `V7-YOLO26m-o2m` | 升级 **`YOLO26m-Pose`** 使空椅误报降 **3×**（11.1%→3.7%），输出 `#9/#10` 手腕关键点驱动手持 HOI；道具换用 `m` 级骨干大幅提升小目标召回。 |
| **V7.1** | `YOLO26m-Pose` | **`V7.1-YOLO11m-BalCal`**（44.9ms） | 引入 **12 类×10 图（50% RGB / 50% 红外 IR）均衡校准** + **`pose_wrist_zoom` (`220×220`) 手腕引导放大**，57 款贝亲 48px+放大跃升至 **98.2% (56/57)**。 |
| **V8 (`v2.2.0` 🏆)** | **`YOLO26m-Pose`** | **`V8-YOLO11m-BalCal`**（40.0ms）+ `V8-YOLO26m` 备选 | **18,927 张零泄漏净化数据集**（删 44 近重复 + 修 1,734 冲突脏框 + 1,000 间 38–108px 小目标 Copy-Paste）；实拍贝亲白盖奶瓶 Stage-1 **`0.650`**，48px S1 **`75.4%`**，**5/5 国行贝亲全召回**。 |

### 为什么不再默认运行旧版 `DOSOD`？
1. **精度全面被自训 V8 碾压**：旧版 `DOSOD` 在室内实拍玻璃/白盖奶瓶与夜间红外场景漏检严重，且频繁将水杯、保温杯误判为奶瓶；自训 `V8-YOLO11m-BalCal` 原生针对 36 类母婴+家居竞争场景训练，兼顾日间 RGB 与夜间 IR，并原生支持 `pose_wrist_zoom` 二轮高清复检。
2. **算力与维护零冗余**：同时叠加 `DOSOD` 会白耗 BPU 带宽且引入二次误报；目前 `v2.2.0` 生产主线仅运行 **`YOLO26m-Pose` + `V8-YOLO11m-BalCal` + `FaceID`**（+ CPU `YAMNet`），整机 BPU 占用维持 ~20–24% / ~41°C。
3. **向后兼容保留**：旧版 `DosodBpuDetector` 代码与 `/etc/babycare/dosod.json` 配置路径完整保留，仅作为无自定义模型时的零训练冷启动降级选项；UI/卡片已自动根据加载模型显示为 **`BPU 道具引擎` / `本地 AI 检出...`**。

---

## 2. RDK X5 实体 BPU 全景赛马基准（1,136 RGB + 299 IR + 57 贝亲 + 实拍 IPC）

> 全部指标均在 **RDK X5 实体 10 TOPS `bayes-e` BPU** 上以原生 `hbm_runtime` 实测（`eval_screened.json` 1,136 张去重零泄漏 RGB 集 + 299 张红外 IR 集 + 57 款官方贝亲 48px 严禁入训集 + 用户真实 TP-LINK IPC 贝亲白盖奶瓶帧）。

| 模型版本（RDK X5 原生 `.bin`） | BPU 延迟 | 硬门控 | 奶瓶 (RGB / IR) | 配方奶粉 (RGB) | 5 类家居 (RGB) | 水杯/保温杯误报 (↓) | 空椅误报 (↓) | 用户实拍白盖奶瓶 (S1) | 57 款贝亲 `48px` S1 | 57 款贝亲 `48px` + 手腕放大 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `V6-YOLO11s`（9.9 MB · 极速版） | **15.9 ms** | 3/8 | 71.5% / 44.4% | 92.0% | 75.8% | 5.3% | **0.0%** | — | 31.6% (18/57) | 80.7% (46/57) |
| `V7-YOLO26m-o2m`（20.0 MB · 原校准） | 42.3 ms | 3/8 | 71.5% / 51.5% | 84.0% | 76.8% | 4.5% | 2.5% | — | 52.6% (30/57) | 84.2% (48/57) |
| `V7.1-YOLO26m-o2m-BalCal`（20.0 MB） | 42.3 ms | 4/8 | 72.3% / 53.8% | 86.0% | 77.4% | 4.5% | 2.5% | — | 66.7% (38/57) | 87.7% (50/57) |
| `V7-YOLO11m`（20.2 MB · 原校准） | 44.9 ms | 4/8 | 75.4% / 56.2% | 92.0% | 80.0% | 4.5% | **0.0%** | — | 40.4% (23/57) | 91.2% (52/57) |
| `V7.1-YOLO11m-BalCal`（20.2 MB） | 44.9 ms | 4/8 | 75.4% / 58.5% | **96.0%** | 81.1% | **3.8%** | **0.0%** | — | 57.9% (33/57) | 98.2% (56/57 · 4/5国行) |
| 🥈 **`V8-YOLO26m-o2m-BalCal`**（20.1 MB） | **38.1 ms** | 4/8 | 73.1% / 55.4% | 76.0% | 74.2% | 7.1% | 2.5% | ❌ 漏检 | 56.1% (32/57) | 91.2% (52/57 · 5/5国行) |
| 🏆 **`V8-YOLO11m-BalCal`（生产默认）** | 40.0 ms | **5/8 (G4–G8)** | **79.2% / 59.2%** | 92.0% | **82.1%** | **4.5%**<sub>@0.35</sub> | **0.0%**<sub>@0.35</sub> | ✅ **`0.650`** | **75.4% (43/57)** | **98.2% (56/57 · 5/5国行)** |

### 3. 根因实证：为什么 GPU FP32 上 `YOLO26m` 更强，但 RDK X5 INT8 BPU 主线选 `YOLO11m`？

我们在 **完全相同的 18,927 张 `yolo_dataset_v8` 数据集、完全相同的 28 轮 AdamW 超参、完全相同的 120 张 50% RGB / 50% IR 均衡校准 `.rgbchw` 张量** 下，对 `V8-YOLO11m` 与 `V8-YOLO26m-o2m` 进行了严格变量控制对比：

| 对比维度 | 🏆 `V8-YOLO11m-BalCal`（DFL 64-ch 头） | 🥈 `V8-YOLO26m-o2m-BalCal`（无 DFL 4-ch 头） | 工程结论 |
| :--- | :---: | :---: | :--- |
| **RTX 5080 GPU FP32 `mAP50` / `mAP50-95`** | 0.5548 / 0.4498 | **0.5633 / 0.4703** | FP32 精度下 `YOLO26m` 架构更强 |
| **INT8 校准分类激活最大动态范围** | **18.88** | 30.97 | `YOLO26m` 尾部激活长尾更剧烈 |
| **INT8 BPU `cls_80 / cls_40 / cls_20` L1 量化误差 (↓)** | **0.78 / 0.87 / 0.78** | 1.05 / 1.13 / 1.20 | **`YOLO26m` 在 INT8 下 L1 误差高 +35%～+54%** |
| **细分类强项对比（RDK X5 实体 BPU）** | 奶瓶 RGB **79.2%** / IR **59.2%**、配方奶粉 **92.0%**、吸奶器 **88.6%**、家居 **82.1%**、婴儿床 IR **48.1%** | 纸尿裤 RGB **58.2%** / IR **60.2%**、湿巾 **91.3%**、安抚奶嘴 **100.0%**、12 视频对照 @0.33 仅 3 误报 | 喂养与家居综合精度 `11m` 压倒性领先；换片/奶嘴 `26m` 占优，保留备选一键切换 |

> **最佳实践结论**：
> - **人体骨骼主引擎（1 类）选 `YOLO26m-Pose`**：单类别检测头在官方校准下量化零压力，空椅误报比 `YOLOv8s-Pose` 降 **3×**，且提供精准 `#9/#10` 手腕关键点。
> - **36 类母婴道具引擎选 `V8-YOLO11m-BalCal`**：DFL 分布头在 `bayes-e` INT8 静态 PTQ 下量化失真显著更低，对小目标/白盖玻璃奶瓶保真度远超无 DFL 4-ch 头，与 `YOLO26m-Pose` 组成当前 RDK X5 最佳异构组合。

---

## 4. V8 零泄漏数据集治理明细（18,927 Train / 1,289 Val）

为彻底消除前代数据中“标签冲突导致水杯/奶瓶、纸尿裤/人体边界模糊”的顽疾，V8 在训练前执行了 5 步自动化清洗与增强：

1. **零泄漏去重与隔离**：遍历 30,056 组 SHA256 与 1,298 组 dHash，剔除 44 张近重复训练样本，确保 1,136 张评估集与 57 张贝亲评估图 **100% 零进入训练与校准**。
2. **1,734 处高 IoU 冲突脏框净化**：
   - `cup / bottle | thermos` 冲突清理 **682 处**
   - `diaper | person` 冲突清理 **406 处**
   - `baby bottle | person` 冲突清理 **312 处**
   - `bed | crib` 冲突清理 **186 处**
   - `phone | nursery` 及其他竞争冲突清理 **148 处**
3. **针对性真实域补采（+667 原始图 → +530 RGB + 530 红外 IR 孪生）**：重点补齐玻璃/白盖奶瓶、温奶器、尿布台与透明玻璃杯/保温杯强干扰硬负样本。
4. **2,200 间 Copy-Paste 合成房间**：其中 **1,000 间专攻 `38–108px` 极小目标尺度**，将 57 款贝亲 `48px` Stage-1 原生召回直接从 `57.9%` 拉升至 **`75.4%`**。
5. **120 张 50% RGB / 50% IR 均衡校准张量**：覆盖 12 个核心母婴+家居竞争类别（每类 10 张，日夜各半），配合 `max-percentile=0.99995` 与多输出高精度配置，彻底消除旧版偏科红外或偏科单类的量化漂移。

---

## 5. 18 项系统可靠性与视频端侧防误报加固清单

经过交叉代码审计（Bug `A`–`N`）与 12 段纯宝宝爬行/睡眠实拍视频回放验证，全部修复均已落入回归测试 [`tests/test_codex_round2_fixes.py`](../tests/test_codex_round2_fixes.py)：

| 编号 | 类别 | 修复前隐患 | v2.2.0 加固方案与验证效果 | 涉及模块 |
| :---: | :--- | :--- | :--- | :--- |
| **A** | 数据补录 | 历史日期手动补录易被短窗防重拦截 | 仅对实时重复提交做防抖，历史补录与显式多条记录强制保留 | `babycare/portal_v2.py` |
| **B** | 动作闭环 | 确认重试重复入库；改类/忽略残留旧记录与 Pin | 全链路幂等确认；改类自动撤回旧 `care_log`；忽略自动取消片段 Pin 并标误报 | `babycare/action_verify.py` |
| **C–D** | 睡眠统计 | 无 `AWAKE` 证据误计夜醒；跨午夜 12 分钟睡眠被切丢 | 严格要求 `AWAKE` 证据才计入醒次；跨 00:00 睡眠会话自动向前后自然日拼接闭合 | `babycare/analytics/sessions.py` |
| **E–G** | 家人陪护 | 同名角色 `person_id` 串号；重入照护者哭声响应延迟归属错乱；`baby_seen` 混入照护候选 | 按 `(person_id, role)` 严格隔离；哭声归属按实际重入时间窗重算；过滤 `baby_seen` 行 | `babycare/gate/interactions.py` |
| **H, L, N** | 门控与停机 | 服务停机/断电期间把空窗误算入睡眠；断流恢复后 `still_too_long` 计时归零 | 进程启动/关闭显式闭合未完区间（断电归 `offline_pct`）；断流恢复保留静止累计时长 | `babycare/gate/intervals.py`, `action_events.py` |
| **I–K, M** | 时间线与反馈 | 高频声学日志挤掉核心喂养/睡眠记录；多道具交叉窗口归并丢失 | 时间线分层查询保证核心照护零截断；改进跨道具合并、反馈回写与安全关停 | `babycare/portal_v2.py`, `action_verify.py` |
| **O1** | 道具防抖 | 同一 `group` 内“奶瓶+口水巾”混投触发假阳性 | 投票键细化为 `(group, canonical_label)` + 空间中心位移门限校验 | `babycare/plugins/dosod/supplement.py` |
| **O2** | 手腕放大 | 盲手腕放大低阈值把宝宝挥舞的小拳头误认成奶瓶（`0.347`） | 引入独立盲放大门限 `recheck_blind_min_score`（代码默认 `0.38`，线上 `0.42`） | `babycare/plugins/dosod/supplement.py` |
| **O3** | 被动道具 | `cup` / `thermometer` / `high chair` / `bib` / `towel` 触发独立动作卡片 | 加入 `_standalone_exclude` 屏蔽独立卡片生成（仍可做上下文辅助） | `babycare/action_verify.py` |
| **O4** | 穿戴纸尿裤 | 独自横躺/爬行宝宝身穿的纸尿裤频繁触发虚假 `diaper_wet` 卡片 | 独立 `diaper` 要求置信 `>=0.62` + 单人横躺宝宝关闭纸尿裤手持判定；**12 段对照视频假卡片 `8 → 0` (-100%)** | `babycare/action_verify.py`, `supplement.py` |

---

## 6. 百度网盘模型仓完整清单与 64 位 SHA256 校验码

- **🔗 公开下载入口（`babycare_release`，免提取码 / 永久有效）**：**<https://pan.baidu.com/s/5GCW0t0hullM4NdQcmhEXEQ>**
- **隐私与合规声明**：网盘全部压缩包均**不含**任何家庭私有照片、API Key、路由器密码或无授权品牌官网原图。

### 6.1 V8 独立目录 (`babycare_release/v8/` · v2.2.0 默认推荐)

| 文件名 | 大小 | 内容与用途 | 完整 64 位 SHA256 |
| :--- | :---: | :--- | :--- |
| **`01_RDK_X5_BPU_V8_YOLO11m_BalCal.zip`** | 17.7 MB | 🏆 **V8 生产默认冠军 BPU 包**（`40.0ms`，`.bin` SHA256 `4d523c898664f204...` + 36 类词表 + PTQ YAML） | `81b43cacfefe6248c4f9a0a34fb031b5f5611508a70d317905cd787b4c80c98c` |
| `02_PyTorch_Weights_Scripts_and_Reports_V8.zip` | 35.6 MB | `V8 best.pt` 权重 + 1,734 冲突清洗/补采/训练脚本 + RDK X5 真机 JSON 报告 | `74da26ea94074a1a6b9773751cedc343b01f3b1829a3477c5f0c86f4910ac823` |
| `03_ONNX_V8_YOLO11m_6head_BPU.zip` | 64.3 MB | `V8-YOLO11m` 6-head FP32 ONNX（用于自定义校准或跨平台移植至 RKNN/TRT） | `c97e6a3c2d4b8ecf68d43eb2c1a88f9fe88112534b396534f1abf4bb0cc787a3` |
| `04_RDK_X5_BPU_V8_YOLO26m_o2m_BalCal.zip` | 17.9 MB | 🥈 **V8-YOLO26m-o2m 备选 BPU 包**（`38.1ms`，纸尿裤 IR `60.2%` / 奶嘴 `100%`） | `14c024bb1e11d5c35ee532c13ceb4be81f2ba697bcd80419f26696d2d85b3e10` |
| `00_README_V8.md` | 2.6 KB | V8 双架构赛马对比说明与部署指引 | `cab375d5f96045f0255fd3be39a1bb524f40887dd8cb29de382f2054b753b7ca` |

### 6.2 V7.1 归档目录 (`babycare_release/` 根目录 · 历史稳定版)

| 文件名 | 大小 | 内容与用途 | 完整 64 位 SHA256 |
| :--- | :---: | :--- | :--- |
| `babycare_rdk_x5_v7.1_assets.zip` | 240.2 MB | V7.1 一键完整合集包 | `7c81a7f9279806f636de4d222cfad9703eb4eae676db890c16f2a95b145b084f` |
| `01_RDK_X5_BPU_Champion_V7.1_YOLO11m_BalCal.zip` | 17.7 MB | V7.1 冠军 BPU 包（配方奶粉 RGB 96.0%，水杯误报 3.8%） | `43690db13281a6b3a306d5f780dc5e6f97dd68608d080980cab04e6177ceb200` |
| `02_RDK_X5_BPU_Alt_V7_YOLO26m_and_V6_YOLO11s.zip` | 26.1 MB | 备选双 BPU 包（`V7-YOLO26m-o2m` + 15.9ms 极速 `V6-YOLO11s`） | `c22407d2c7161621b48891eb9219a8948a9d472d4641976589d5fb134bbe002b` |
| `03_PyTorch_Weights_Scripts_and_Reports_V7.1.zip` | 35.6 MB | V7.1 `best.pt` 权重、脚本与真机验收 JSON | `0cc645bb9db2d0b35f323bd19f42f8ceb48454df4aae538385abd9d67f20ab` |
| `04_ONNX_V6_YOLO11s_6head_BPU.zip` | 31.1 MB | `V6-YOLO11s` 6-head FP32 ONNX | `90b5ac02c57ba6fcb4641ab3fb2120e7b286bdacb076fec5292cd8822451a5bc` |
| `05_ONNX_V7_YOLO11m_6head_BPU.zip.part1` | 32.1 MB | `V7-YOLO11m` 6-head ONNX 分卷 1（`cat part1 part2 > out.zip`） | `c28ef517b027198e545a82fd8550af0ce8b96637f829c24a339f0a9cab85c19d` |
| `05_ONNX_V7_YOLO11m_6head_BPU.zip.part2` | 32.1 MB | `V7-YOLO11m` 6-head ONNX 分卷 2 | `cd097db758528e4ce251dc7cdcd473ca2f49cd69303924b758fd72bc54f1dd24` |
| `00_README_AND_DEPLOY.md` | 3.2 KB | V7.1 离线部署说明 | `d6a2ebb1ed176b9cd66c420df5b6445eaaf0a88892e84eb1d39716aec3a3c786` |

### 6.3 RDK X5 1 分钟模型部署与切换示例（V8 默认）

```bash
# 1. 下载并解压 V8 冠军包（校验 sha256sum 匹配 81b43cacfefe6248...）
unzip 01_RDK_X5_BPU_V8_YOLO11m_BalCal.zip -d /tmp/v8
sudo mkdir -p /opt/babycare/models/nursery
sudo cp /tmp/v8/babycare_nursery_v8_yolo11m_balcal_bayese_640x640_nv12.bin /opt/babycare/models/nursery/
sudo cp /tmp/v8/nursery_v7_vocab.json /opt/babycare/models/nursery/
sudo chown -R babycare:babycare /opt/babycare/models/nursery

# 2. 更新 /etc/babycare/dosod.json（保留原配置文件路径以 100% 向后兼容）：
#    "enabled": true,
#    "detector_type": "yolo_bpu",
#    "model_path": "/opt/babycare/models/nursery/babycare_nursery_v8_yolo11m_balcal_bayese_640x640_nv12.bin",
#    "vocab_path": "/opt/babycare/models/nursery/nursery_v7_vocab.json",
#    "score_threshold": 0.33,
#    "recheck_min_crop_px": 220,
#    "recheck_blind_min_score": 0.42

# 3. 重启生效并体检
sudo systemctl restart babycare-gate
cd /opt/babycare/app && sudo -u babycare python3 -m babycare.doctor
```

> 若需切换为备选模型 **`V8-YOLO26m-o2m-BalCal`** 或极速 **`V6-YOLO11s`**，仅需解压对应 `.bin` 并替换 `model_path` 后重启 `babycare-gate`（`yolo_bpu` 后端自动识别 DFL 64-ch 与 DFL-free 4-ch 输出头）。完整从零训练、导出与编译命令详见 [`training/nursery_det/README.md`](../training/nursery_det/README.md)。
