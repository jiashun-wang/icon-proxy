#!/usr/bin/env bash
# 用合成数据在系统临时目录测试；不接触项目 data/dist。
set -Eeuo pipefail
ROOT=$(CDPATH= cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
# Bash 3.2 无法运行本构建；仅在版本足够时执行会构建完整流程的测试。
if (( BASH_VERSINFO[0] < 4 )); then
    printf '需要 Bash 4.3+ 才能构建项目\n' >&2
    exit 2
fi
printf '运行脚本回归测试（仅合成的测试图片）\n'
exec python3 "$ROOT/scripts/tests/regression.py" "$ROOT"
