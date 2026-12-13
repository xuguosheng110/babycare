# Contributing to Babycare

感谢你关注并参与 Babycare 开源项目！为了让项目长期保持稳定、隐私安全与易复现，提交贡献前请参考以下规范：

## 1. 开发与测试约定
- **零明文凭据**：严禁将 RTSP 密码、Wi-Fi 密码、API Key、Webhook URL、SSH 私钥或个人家庭内网 IP 写入代码、配置示例或文档，一律使用占位符（如 `@IPC_PASS@`）与 `.example` 模板。
- **低耦合与轻量依赖**：核心 Python 服务尽量保持标准库优先，硬件驱动与可选外设按 `third_party/`（通用驱动库）与 `accessories/`（Babycare 适配层）解耦维护。
- **本地回归测试**：提交 PR 前请运行：
  ```bash
  make test
  ```
  确保全部单元测试通过（GitHub Actions `core-tests` 会在每次 push / PR 自动验证）。

## 2. 提交风格
推荐使用简洁的 Conventional Commits 前缀：
- `feat:` 新功能（如新配件模块、声学场景或看板能力）
- `fix:` Bug 修复（含单元测试覆盖）
- `docs:` 文档与快速上手指南改进
- `refactor:` 结构重构（不改变对外行为）

## 3. 安全与非医疗边界
Babycare 是家庭日常记录与看护辅助工具，所有界面文案与文档均不得宣称具备医疗诊断、急救或 SIDS 预防能力。
