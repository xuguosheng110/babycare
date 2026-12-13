# W1 (4)：YAMNet 哭声离线检出率/误报率（2026-10-21，X5 CPU）

方法：X5 上离线回放，未外放任何声音。所有文件经 ffmpeg 转为 48 kHz 单声道 s16（与 PIXY 实采格式一致），
走与实时相同的 `YamnetCry` 前端（重采样到 16 kHz，0.975 s 窗，0.5 s 步长）。规则 `CryRule`：最近 n 窗中 ≥k 窗分数 ≥ 阈值即触发，
触发后 30 s 不应期。来源、许可、归档 SHA256 见 `experiments/cry-eval-w1-assets.json`，全量扫描结果见 `experiments/cry-eval-w1-sweep.json`，
脚本 `experiments/cry_eval_w1.py`。音频不进 Git；办公室录像只读，解码前后 sha256 一致。

数据：正例 ESC-50 crying_baby 40 段（5 s）+ donateacry 清洗集 457 段（~7 s，8 kHz 手机录音）；
负例 ESC-50 其他 49 类 1960 段、Mini LibriSpeech 成人朗读 1.82 h（1089 段）、公司 PIXY 办公室音轨 2.49 h（69 个文件，含人声/键盘/环境噪声）。共 54,700 窗。

负例分数上限（"Baby cry, infant cry"）：成人语音最大 0.004，办公室最大 0.0195（p99.9 0.0078）。

| 规则（Baby cry 分数） | ESC 哭声检出 | donateacry 检出 | 中位触发延迟 | ESC 负例误触发 | 语音 误报/h | 办公室 误报/h |
|---|---|---|---|---|---|---|
| ≥0.05，1/1（单窗） | 100% | 92.3% | 1.5 s | 1.73% | 0 | 0 |
| ≥0.05，2/3 | 100% | 84.7% | 2.0 s | 0.82%（猫 7、木门吱呀 6） | 0 | 0 |
| **≥0.10，2/3（推荐）** | **95%** | **78.3%** | **2.0 s** | **0.36%（木门 4、猫 3）** | **0** | **0** |
| ≥0.10，3/4 | 82.5% | 68.3% | 2.5 s | 0.15% | 0 | 0 |
| ≥0.20，2/3 | 90% | 68.1% | 2.0 s | 0.31% | 0 | 0 |
| ≥0.30，2/3 | 82.5% | 64.3% | 2.0 s | 0.20% | 0 | 0 |
| ≥0.50，2/3 | 77.5% | 55.8% | 2.5 s | 0.20% | 0 | 0 |
| ≥0.20，4/6 | 67.5% | 47.9% | 3.0 s | 0% | 0 | 0 |
| max(baby, Crying/sobbing) ≥0.10，2/3 | 100% | 84.5% | 2.0 s | 1.02%（猫 9、木门 6、呼吸 3） | 0 | 0 |

推荐默认（`babycare/audio/cry_rule.py`）：变体 baby；阈值 0.10；2/3 窗（≈1.5 s 内两窗）；不应期 30 s；音频间隙时 `reset()`，窗口不跨间隙。
理由：语音/办公室在所有组合下均 0 误报，阈值 0.10 是办公室最大分的 5 倍余量；与 0.05 相比误触发减半、ESC 检出只降 1 段；
单窗规则与 Crying/sobbing 合并都会引入呼吸/笑声误触发，不采用。

局限：
- 片段很短（5–7 s），检出率是"≥5 s 哭声片段"的代理，n 大的规则在短片段上被低估；真实持续哭闹检出应更高，延迟另测。
- ESC-50 与 YAMNet 训练集（AudioSet/Freesound）可能重叠，结果偏乐观；fold3 曾在 10-08 评测中使用。
- donateacry 为 8 kHz 电话带宽、自标注、来源少数家庭；检出率偏低部分源于带宽。
- 负例没有电视/视频里的婴儿哭声、家庭真实环境、夜间安静场景；"猫叫/木门吱呀"是已知易混类。
- 未在 PIXY 实采婴儿哭声上验证（不外放声音的约束下无法现场构造），需真实家庭试用 + 一键标注数据。

## 在线接入（2026-10-23）

- `babycare.gate.cry_monitor.CryMonitor`：UNIX socket PCM → YAMNet（threads=1）→ CryRule k-of-n；写入 `cry_events`；可选 `record_on_cry` 触发 spooler。
- 配置 `/etc/babycare/cry.json`：`enabled`（默认 true）、threshold/k/n/refractory、model_path；`--no-cry` 可关。
- 状态：`/run/babycare/cry-status.json`。
- 公司板验证：仅重启 gate；audio **0 gaps** 连续；15s 内 windows≈20、invoke_ms_p50≈42、fires=0（安静办公室）；ESC-50 `crying_baby` 离线回放可触发 k-of-n（例 max=0.5，fire@3.5s）。办公室未外放喇叭。
- 局限：在线触发未用真婴儿哭声注入；靠离线片段证明规则 + 在线窗口计数证明加载。
