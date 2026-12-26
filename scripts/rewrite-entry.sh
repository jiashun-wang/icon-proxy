#!/usr/bin/env bash
# Make 的离线 JSON 改写入口。只检查 JSON 和路径；不执行任何图片转换。
set -Eeuo pipefail
SCRIPT_DIR=$(CDPATH= cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
source "$SCRIPT_DIR/lib/common.sh"

python_cmd=python3
if [[ ${1-} == rewrite-json ]]; then
    shift
    args=()
    while [[ $# -gt 0 ]]; do
        case $1 in
            --python)
                [[ $# -gt 1 && -n $2 ]] || die '--python 需要 Python 命令'
                python_cmd=$2
                shift 2
                ;;
            --target|--old-base-url|--old-iconset-dir|--base-url|--iconset-dir)
                [[ $# -gt 1 && -n $2 ]] || die "$1 不可为空"
                args+=("$1" "$2")
                shift 2
                ;;
            --old-prefix|--prefix)
                [[ $# -gt 1 ]] || die "$1 需要值"
                if [[ $1 == --rename-set && -z $2 ]]; then shift 2; continue; fi
                args+=("$1" "$2")
                shift 2
                ;;
            --dry-run|--apply|--rewrite-prefix) args+=("$1"); shift ;;
            --rename-set)
                [[ $# -gt 1 ]] || die "--rename-set 需要值"
                if [[ -n $2 ]]; then args+=("$1" "$2"); fi
                shift 2
                ;;
            *) die "不支持的重写参数：$1" ;;
        esac
    done
    exec "$python_cmd" "$SCRIPT_DIR/rewrite-json.py" "${args[@]}"
fi
die '仅供 make rewrite-json 调用'
