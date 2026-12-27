#!/usr/bin/env bash
# 可以单独校验 dist；设置 VERIFY_PIXELS=1 再做源图与输出图比对。配置中的渠道 JSON 由 JSON_DIR 指定。
set -Eeuo pipefail
umask 022
SCRIPT_DIR=$(CDPATH= cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
PROJECT_DIR=$(CDPATH= cd -P -- "$SCRIPT_DIR/.." && pwd -P)
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

usage() {
    cat <<'EOF'
用法：bash scripts/verify.sh [--config FILE] [--target DIR] [--channel NAME]

无需转换即可复核图片、清单和 URL。默认校验 GitHub 渠道；--channel 选择 Cloudflare 或 jsDelivr。默认只核验 WebP 容器和清单；
VERIFY_PIXELS=1 额外逐张解码并比对已支持格式的透明度、颜色及尺寸。
SVG 另做无损对照（受本地渲染器/字体影响），可设 VERIFY_ALLOW_SVG_DIFF=1 跳过该对照。
EOF
}

CONFIG="$PROJECT_DIR/scripts/config.sh"
TARGET="$PROJECT_DIR/dist"
DIST_OPTION=""
CONFIG_PATH_PARENT=$PWD
# Make verify 可为指定渠道临时提供 JSON_DIR 与图片 URL；这两个显式值覆盖本轮配置。
if [[ -n ${JSON_DIR+x} ]]; then VERIFY_JSON_DIR_OVERRIDE=$JSON_DIR; else unset VERIFY_JSON_DIR_OVERRIDE; fi
if [[ -n ${ICON_BASE_URL+x} ]]; then VERIFY_BASE_URL_OVERRIDE=$ICON_BASE_URL; else unset VERIFY_BASE_URL_OVERRIDE; fi
CHANNEL_OPTION=""
while [[ $# -gt 0 ]]; do
    case $1 in
        --config) [[ $# -ge 2 && -n $2 ]] || die '--config 需要文件名'; CONFIG_CLI=$2; shift 2 ;;
        --target) [[ $# -ge 2 && -n $2 ]] || die '--target 需要目录名'; TARGET=$2; DIST_OPTION=1; shift 2 ;;
        --channel) [[ $# -ge 2 && -n $2 ]] || die '--channel 需要渠道名'; CHANNEL_OPTION=$2; shift 2 ;;
        --help|-h) usage; exit 0 ;;
        *) die "未知选项：$1（使用 --help 查看说明）" ;;
    esac
done
if [[ -n ${CONFIG_CLI:-} ]]; then CONFIG=$(resolve_config "$CONFIG_CLI" "$CONFIG_PATH_PARENT"); fi
require_config "$CONFIG"
load_config
if [[ -n $CHANNEL_OPTION ]]; then
    [[ -z ${VERIFY_JSON_DIR_OVERRIDE+x} && -z ${VERIFY_BASE_URL_OVERRIDE+x} ]] || die '请只选 --channel 或 JSON_DIR/ICON_BASE_URL 中的一种渠道覆盖方式'
    found_channel=0
    for candidate in ${ICON_CHANNEL_NAMED_BASES-}; do
        if [[ $candidate == "$CHANNEL_OPTION" ]]; then found_channel=1; break; fi
    done
    (( found_channel == 1 )) || die "未配置渠道：$CHANNEL_OPTION（请核对 web/ 下的实际目录名）"
    export JSON_DIR="$CHANNEL_OPTION" ICON_BASE_URL="${ICON_CHANNEL_BASE_URLS[$CHANNEL_OPTION]}"
elif [[ -n ${VERIFY_BASE_URL_OVERRIDE+x} ]]; then ICON_BASE_URL=$VERIFY_BASE_URL_OVERRIDE
fi
if [[ -n ${VERIFY_JSON_DIR_OVERRIDE+x} ]]; then JSON_DIR=$VERIFY_JSON_DIR_OVERRIDE; fi
if [[ -z $DIST_OPTION ]]; then
    if [[ $DIST_DIR == /* ]]; then TARGET=$DIST_DIR
    else TARGET="$PROJECT_DIR/$DIST_DIR"
    fi
fi
validate_config "$TARGET"
TARGET=$(resolve_existing "$TARGET")
JSON_TARGET=""
if [[ -n ${JSON_DIR+x} ]]; then
    web_root=$(resolve_existing "$PROJECT_DIR/web")
    JSON_TARGET=$(resolve_existing "$web_root/$JSON_DIR")
    [[ $(resolve_output "$JSON_TARGET") == "$web_root/$JSON_DIR" ]] || die 'JSON_DIR 的渠道根 web 必须是独立目录，不能通过软链接指向其他位置'
    [[ $JSON_TARGET != "$TARGET" && $JSON_TARGET != "$TARGET"/* && $TARGET != "$JSON_TARGET"/* ]] || die 'JSON_DIR 与图片目录不能在彼此内部，请分别使用独立目录'
fi
TEMP_SOURCE=""
cleanup_verify() { if [[ -n $TEMP_SOURCE && -d $TEMP_SOURCE ]]; then rmdir -- "$TEMP_SOURCE"; fi; }
trap cleanup_verify EXIT
if [[ -n ${VERIFY_SOURCE:-} ]]; then SOURCE=$(resolve_existing "$VERIFY_SOURCE")
else
    if [[ -d $PROJECT_DIR/icon ]]; then SOURCE=$(resolve_existing "$PROJECT_DIR/icon")
    elif (( ${VERIFY_PIXELS:-0} == 1 )); then die '缺少像素验证源目录；请使用 VERIFY_SOURCE 指定'
    else
        TEMP_SOURCE=$(mktemp -d "${TMPDIR:-/tmp}/icon-proxy-empty-source.XXXXXX")
        SOURCE=$TEMP_SOURCE
    fi
fi
# 像素验证时可指定独立源树；只读，不能指向发布目录本身或其内部。
if [[ -n ${VERIFY_SOURCE:-} ]] || [[ -d $PROJECT_DIR/icon ]]; then validate_paths "$SOURCE" "$TARGET"; fi
require_commands webpinfo python3
export ICON_PROXY_TARGET="$TARGET" ICON_PROXY_VERIFIED_SOURCE="$SOURCE"
if [[ -n $JSON_TARGET ]]; then export ICON_PROXY_JSON_TARGET="$JSON_TARGET"; else unset ICON_PROXY_JSON_TARGET; fi
export ICON_PROXY_VERIFY_PIXELS="${VERIFY_PIXELS:-0}"
export ICONSET_DIR="${ICONSET_DIR-.}" ICON_BASE_URL PATH_SEGMENT_PREFIX WEBP_MAX_SIDE WEBP_SVG_MIN_SIZE
export WEBP_LOSSLESS WEBP_QUALITY
if [[ $ICON_PROXY_VERIFY_PIXELS == 1 ]]; then
    require_commands magick rsvg-convert cwebp
fi
python3 "$SCRIPT_DIR/lib/verify.py"
