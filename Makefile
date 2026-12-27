# Icon Proxy：在项目根目录执行 `make` 即可全量转换、生成清单并校验。
# 兼容 macOS 自带 GNU Make 3.81；可通过下面三个命令变量指向项目副本或另一个分发目录。
PYTHON ?= python3
SOURCE = icon
TARGET ?= dist
CONFIG ?=
VERIFY_ARGS =
BUILD_ARGS =
RENDER_TIMEOUT ?= 30
RENDER_ATTEMPTS ?= 2
FAILURE_REPORT ?=
SHELL := /bin/bash
# 命令行显式 SOURCE 覆盖；默认 icon 留给各入口按配置/发布目录决定。
ifneq ($(filter command% environment%,$(origin SOURCE)),)
SOURCE_OPTION = --source "$(strip $(SOURCE))"
else
SOURCE_OPTION =
endif

.DEFAULT_GOAL := all
.PHONY: help all build verify rewrite-json test clean

comma := ,
space := $(subst ,, )
# 可选；为空只生成 GitHub。可指定 Cloudflare、jsDelivr 或逗号分隔的组合。
CHANNEL ?=
REWRITE_BASE_URL ?=
REWRITE_ICONSET_DIR ?=
REWRITE_PREFIX ?=
REWRITE_RENAME_SET ?=
REWRITE_OLD_BASE_URL ?=
REWRITE_OLD_ICONSET_DIR ?=
REWRITE_RENAME_PREFIX ?=

help:
	@printf '%s\n' \
		'用法：make [目标] [VAR=值]' \
		'' \
		'  make / make all    全量转换、生成 JSON、校验并更新 TARGET（默认 dist）' \
		'  make build        同上；可附加参数，如 BUILD_ARGS="--config my-release.sh"' \
		'  make rewrite-json 按配置批量改 JSON 的 baseURL、图标集路径和清单文件名；不处理图片' \
		'  make verify       只读校验目标及清单；加 VERIFY_PIXELS=1 对照源图像素' \
		'  make test         运行合成数据测试；不转换真实 icon 或 dist' \
		'  make clean        清除项目内的分发目录（默认 dist；不删除 icon；勿用于需保留的目录）' \
		'  make help         显示本说明' \
		'' \
		'可设置 RENDER_TIMEOUT（单图渲染秒数，默认 30）、RENDER_ATTEMPTS（默认 2）、FAILURE_REPORT（TSV 路径）。' \
		'有超时/失败时会跳过该项并写报告；若有未交付图标则保留旧版 dist 且返回非零。' \
		'可覆盖变量：PYTHON、SOURCE、TARGET、CONFIG；URL 在 scripts/config.sh 修改。' \
		'JSON 在 web/ 下；默认只更新 github；make CHANNEL=Cloudflare 或 make CHANNEL=jsDelivr 才增加对应渠道。' \
		'Cloudflare 图片前缀 https://figures.de5.net；123pan 分享链接请单独运行 python3 scripts/build-123pan.py。' \
		'图标集目录从 icon/ 自动推导，JSON 保留原名，根图片用 dist.json；无需 ICONSET_DIR。' \
		'基础 URL、可选清单前缀、WebP 质量等仍在 scripts/config.sh 或 CONFIG 指定的配置中修改。'

# 统一调用底层入口；单独配置时构建和校验可用同一 CONFIG=路径，TARGET 指向执行目录下的结果。
all: build

build:
	@ICON_PROXY_RENDER_TIMEOUT="$(strip $(RENDER_TIMEOUT))" ICON_PROXY_RENDER_ATTEMPTS="$(strip $(RENDER_ATTEMPTS))" \
		bash scripts/make-entry.sh build $(if $(strip $(CONFIG)),--config "$(strip $(CONFIG))") \
		$(SOURCE_OPTION) --render-timeout "$(strip $(RENDER_TIMEOUT))" --render-attempts "$(strip $(RENDER_ATTEMPTS))" \
		$(if $(strip $(FAILURE_REPORT)),--failure-report "$(strip $(FAILURE_REPORT))") \
		$(foreach channel,$(subst $(comma),$(space),$(strip $(CHANNEL))),--channel "$(strip $(channel))") \
		--target "$(strip $(TARGET))" $(BUILD_ARGS)

verify:
	@bash scripts/make-entry.sh verify $(if $(strip $(CONFIG)),--config "$(strip $(CONFIG))") \
		$(SOURCE_OPTION) \
		$(foreach channel,$(subst $(comma),$(space),$(strip $(CHANNEL))),--channel "$(strip $(channel))") \
		--target "$(strip $(TARGET))" $(VERIFY_ARGS)

# 只改 JSON，绝不重新转换图片。旧 URL 根默认从现有 JSON 的实际文件路径推导；
# 改写后使用配置新值。默认仅预览，REWRITE_DRY_RUN=0 才写入。
rewrite-json:
	@PYTHON="$(strip $(PYTHON))" bash scripts/make-entry.sh rewrite-json \
		$(if $(strip $(CONFIG)),--config "$(strip $(CONFIG))") --target "$(strip $(TARGET))" \
		$(if $(strip $(REWRITE_OLD_BASE_URL)),--old-base-url "$(strip $(REWRITE_OLD_BASE_URL))") \
		$(if $(strip $(REWRITE_OLD_ICONSET_DIR)),--old-iconset-dir "$(strip $(REWRITE_OLD_ICONSET_DIR))") \
		$(if $(strip $(REWRITE_BASE_URL)),--base-url "$(strip $(REWRITE_BASE_URL))") \
		$(if $(strip $(REWRITE_ICONSET_DIR)),--iconset-dir "$(strip $(REWRITE_ICONSET_DIR))") \
		$(if $(strip $(REWRITE_PREFIX)),--prefix "$(strip $(REWRITE_PREFIX))") \
		$(if $(strip $(REWRITE_RENAME_SET)),--rename-set "$(strip $(REWRITE_RENAME_SET))") \
		$(if $(filter 1 yes true,$(strip $(REWRITE_RENAME_PREFIX))),--rewrite-prefix --prefix "$(strip $(REWRITE_PREFIX))") \
		$(if $(filter 0 no false,$(strip $(REWRITE_DRY_RUN))),--apply,--dry-run)

# 独立验收脚本仅创建并处理自己的临时项目；不改变真实 icon 或 dist。
test:
	@PYTHON="$(strip $(PYTHON))" bash scripts/make-entry.sh smoke-tests

# 目标只是配置中的分发目录。删除前由脚本校验路径并拒绝根目录、符号链接、源目录及项目父目录。
clean:
	@bash scripts/make-entry.sh clean $(if $(strip $(CONFIG)),--config "$(strip $(CONFIG))") \
		$(if $(strip $(TARGET)),--target "$(strip $(TARGET))")
