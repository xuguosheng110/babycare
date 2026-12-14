# Babycare — One-command Developer & Deployment Makefile
.DEFAULT_GOAL := help
PYTHON ?= python3

.PHONY: help test install install-all install-lcd install-wifi-ap install-dosod doctor wifi-guide wifi-status wifi-ap lcd-status clean

help: ## 显示所有常用命令说明
	@echo "Babycare 常用命令："
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36mmake %-16s\033[0m %s\n", $$1, $$2}'

test: ## 运行全部 Python 离线单元测试
	$(PYTHON) -m unittest discover -s tests -v

install: ## 一键安装 Babycare 核心服务与离线自动配网（推荐新手）
	sudo bash scripts/quickstart.sh --enable-all --with-wifi-ap

install-all: ## 一键安装核心服务 + 离线自动配网 + 3.5寸 SPI 触控屏配件
	sudo bash scripts/quickstart.sh --enable-all --with-wifi-ap --with-lcd35f

install-lcd: ## 仅安装微雪 3.5寸 SPI 触控屏驱动库（third_party/rdk-lcd35f）与触控看板
	sudo ENABLE_KIOSK=1 bash accessories/spi_lcd35f/install.sh

install-wifi-ap: ## 仅启用无网自动热点配网守护与免密权限
	sudo bash scripts/quickstart.sh --wifi-only

install-dosod: ## 下载官方 DOSOD-S RDK X5 BPU 模型（无 ROS2）并启用照护道具补充检测
	sudo bash scripts/download_dosod_model.sh --enable

doctor: ## 一键运行系统健康体检（BPU/磁盘/RTSP/YAMNet/服务/局域网入口）
	$(PYTHON) -m babycare doctor

wifi-guide: ## 打印离线配网热点名称、密码、触发规则与换环境操作指引
	$(PYTHON) -m babycare wifi guide

wifi-status: ## 查看板卡 Wi-Fi 与离线热点 JSON 状态
	$(PYTHON) -m babycare wifi status

wifi-ap: ## 手动开启离线配网热点（Babycare-Setup-XXXX）
	sudo $(PYTHON) -m babycare wifi ap-start

lcd-status: ## 检查 3.5寸 SPI 屏硬件与驱动状态
	rdk-lcd35f-status

clean: ## 清理本地编译缓存
	rm -rf third_party/rdk-lcd35f/build
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
