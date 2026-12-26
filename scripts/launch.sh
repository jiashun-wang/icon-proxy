#!/usr/bin/env bash
# 全量构建入口；选项、暂存与校验均由 build.sh 统一处理。
# 适合从项目根目录运行，也允许从任意目录调用或作为定时/发布任务的启动器。
set -Eeuo pipefail
SCRIPT_DIR=$(CDPATH= cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec bash "$SCRIPT_DIR/build.sh" "$@"
