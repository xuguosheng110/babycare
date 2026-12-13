# Babycare Engineering & Agent Guide (`AGENTS.md`)

This document defines the engineering boundaries and conventions for contributors and AI coding agents working on **Babycare**.

## 1. Core Design Principles
- **LAN-Only & Offline-First**: Core monitoring, 24/7 continuous recording, BPU vision, YAMNet audio, `:8088` daily hub, `:8090` management panel, and offline Wi-Fi AP provisioning must work completely without internet access. Never add external CDN dependencies to web templates.
- **Zero Plaintext Secrets in Git**: Never commit RTSP credentials, Wi-Fi passwords, API keys, Feishu webhooks/secrets, SSH keys, personal home IPs, real MAC addresses, or family photos/audio/video. Always use `.example` templates and runtime `/etc/babycare/*` files (`chmod 0600`).
- **Honest Non-Medical Scope**: Babycare is a family care logging and observation assistant. Never claim medical diagnosis, clinical monitoring, or SIDS prevention. Daily time-budget bars must strictly sum to `100.0%`.
- **Hardware Abstraction & Clean Layering**:
  - `babycare/` — Core Python edge services (stdlib-first, lightweight optional AI deps).
  - `third_party/` — Project-agnostic reusable hardware driver libraries (e.g. `third_party/rdk-lcd35f/`), kept free of Babycare business logic.
  - `accessories/` — Optional Babycare hardware accessory integrations (e.g. `accessories/spi_lcd35f/`), communicating with core services exclusively over local HTTP APIs.

## 2. Verification Before Commit
- Run unit tests from the repository root:
  ```bash
  make test
  ```
- Keep Linux shell scripts (`*.sh`, `Makefile`, `*.service*`, `rdk-screen35f`) in Unix LF line endings (enforced via `.gitattributes`).
- On RDK X5 hardware deployments, verify end-to-end health with `babycare-doctor`.
