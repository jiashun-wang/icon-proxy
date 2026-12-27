#!/usr/bin/env bash
# 将上游图标集整体构建到暂存目录，成功并校验后才替换分发目录。
set -Eeuo pipefail
umask 022

SCRIPT_DIR=$(CDPATH= cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
PROJECT_DIR=$(CDPATH= cd -P -- "$SCRIPT_DIR/.." && pwd -P)
BUILD_SCRIPT_DIR=$SCRIPT_DIR
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

usage() {
    cat <<'EOF'
用法：bash scripts/build.sh [选项]

  --config FILE       覆盖默认配置（scripts/config.sh）
  --source DIR        覆盖 WebP 转换的源目录（默认 <项目>/icon）
  --target DIR        覆盖图片分发目录（默认 <项目>/dist，不包含渠道 JSON）
  --channel NAME      追加生成本渠道的 JSON（如 Cloudflare、jsDelivr）；默认只生成 github
  --skip-existing     已是 WebP 时复制原字节（默认也保留），仍会解码校验
  --render-timeout SEC 栅格解码和单个 SVG 渲染时限（默认 30，1..3600）
  --allow-static-ico  仅导出多尺寸 ICO 的静态最大一帧为 WebP（默认拒绝）
  --render-attempts N  仅兼容旧入口；可续跑构建跳过失败图，续跑只重做失败/未完成项
  --failure-report FILE  失败时写 TSV；成功后不生成，也不覆盖同路径旧报告
  --help              显示本说明

--source 与 --target 必须互不包含，且不可同名。已有 --target 不会增量混用；
成功的构建会替换它。需要保留其他文件时，请通过 --config 和 --target 选择独立目录。
EOF
}

CONFIG="$PROJECT_DIR/scripts/config.sh"
SOURCE="$PROJECT_DIR/icon"
BUILD_PROJECT_DIR=$PROJECT_DIR
TARGET=""
CALLER_PWD=$PWD
OPT_CONFIG=""
OPT_SOURCE=""
OPT_TARGET=""
SKIP_WEBP=0
OPTIONS_RENDER_TIMEOUT=30
OPTIONS_RENDER_ATTEMPTS=2
OPTIONS_FAILURE_REPORT=""
CHANNEL_OPTIONS=()
while [[ $# -gt 0 ]]; do
    case $1 in
        --config) [[ $# -ge 2 && -n $2 ]] || die '--config 需要文件名'; OPT_CONFIG=$2; shift 2 ;;
        --source) [[ $# -ge 2 && -n $2 ]] || die '--source 需要目录名'; OPT_SOURCE=$2; shift 2 ;;
        --target) [[ $# -ge 2 && -n $2 ]] || die '--target 需要目录名'; OPT_TARGET=$2; shift 2 ;;
        --skip-existing) SKIP_WEBP=1; shift ;;
        --allow-static-ico) ICON_PROXY_ALLOW_STATIC_ICO=1; shift ;;
        --channel) [[ $# -ge 2 && -n $2 ]] || die '--channel 需要渠道名'; CHANNEL_OPTIONS+=("$2"); shift 2 ;;
        --render-timeout) [[ $# -ge 2 ]] || die '--render-timeout 需要 1..3600 秒数'; OPTIONS_RENDER_TIMEOUT=$2; shift 2 ;;
        --render-attempts) [[ $# -ge 2 ]] || die '--render-attempts 需要 1..10 次数'; OPTIONS_RENDER_ATTEMPTS=$2; shift 2 ;;
        --failure-report) [[ $# -ge 2 && -n $2 ]] || die '--failure-report 需要文件路径'; OPTIONS_FAILURE_REPORT=$2; shift 2 ;;
        --help|-h) usage; exit 0 ;;
        *) die "未知选项：$1（使用 --help 查看说明）" ;;
    esac
done

validate_nonnegative_int OPTIONS_RENDER_TIMEOUT "$OPTIONS_RENDER_TIMEOUT" 1 3600
validate_nonnegative_int OPTIONS_RENDER_ATTEMPTS "$OPTIONS_RENDER_ATTEMPTS" 1 10
if [[ -n ${ICON_PROXY_RENDER_TIMEOUT+x} ]]; then validate_nonnegative_int ICON_PROXY_RENDER_TIMEOUT "$ICON_PROXY_RENDER_TIMEOUT" 1 3600; fi
if [[ -n ${ICON_PROXY_RENDER_ATTEMPTS+x} ]]; then validate_nonnegative_int ICON_PROXY_RENDER_ATTEMPTS "$ICON_PROXY_RENDER_ATTEMPTS" 1 10; fi
# 配置路径未解析前，明确拒绝环境预设的无效测试值；环境参数优先于默认配置。
for key in WEBP_LOSSLESS WEBP_QUALITY WEBP_METHOD WEBP_MAX_SIDE WEBP_SVG_MIN_SIZE ALLOW_ICO; do
    if [[ -n ${!key+x} ]]; then
        case $key in
            WEBP_QUALITY) validate_nonnegative_int WEBP_QUALITY "$WEBP_QUALITY" 0 100 ;;
            WEBP_METHOD) validate_nonnegative_int WEBP_METHOD "$WEBP_METHOD" 0 6 ;;
            WEBP_MAX_SIDE) validate_nonnegative_int WEBP_MAX_SIDE "$WEBP_MAX_SIDE" 0 100000 ;;
            WEBP_SVG_MIN_SIZE) validate_nonnegative_int WEBP_SVG_MIN_SIZE "$WEBP_SVG_MIN_SIZE" 0 100000 ;;
            *) validate_nonnegative_int "$key" "${!key}" 0 1 ;;
        esac
    fi
done
if [[ -n $OPT_CONFIG ]]; then CONFIG=$(resolve_config "$OPT_CONFIG" "$CALLER_PWD"); fi
require_config "$CONFIG"
# 命令行路径先保留为字面绝对路径；真正加载时统一填充默认值。
load_config "$CONFIG"
# 默认只发 GitHub；有 --channel 才增加所选渠道。未选渠道仅保留配置映射，不改它们的输出。
selected_channel_names=""
for requested_channel in "${CHANNEL_OPTIONS[@]}"; do
    [[ $requested_channel != *[[:cntrl:]]* ]] || die '--channel 不能包含换行或其他控制字符'
    matched_channel=0
    for configured_channel in ${ICON_CHANNEL_NAMED_BASES-}; do
        if [[ $configured_channel == "$requested_channel" ]]; then matched_channel=1; break; fi
    done
    (( matched_channel == 1 )) || die "未配置渠道：$requested_channel（请核对 web/ 下的实际目录名与配置大小写）"
    if [[ $selected_channel_names != *$'\n'$requested_channel$'\n'* ]]; then selected_channel_names+="$requested_channel"$'\n'; fi
done
if [[ -n $selected_channel_names ]]; then
    [[ -n ${JSON_DIR-} && $JSON_DIR != . ]] || die '按渠道构建需要设置默认 JSON_DIR（例如 github）'
    export ICON_PROXY_CHANNEL_CONFIG="$CONFIG" ICON_PROXY_CHANNEL_NAMES="$selected_channel_names" ICON_PROXY_CHANNEL_SELECTOR=1
fi
if [[ -n $OPT_TARGET ]]; then TARGET=$OPT_TARGET; fi
if [[ -n $OPT_SOURCE ]]; then SOURCE=$OPT_SOURCE; fi
if [[ -z $TARGET ]]; then
    if [[ $DIST_DIR == /* ]]; then TARGET=$DIST_DIR
    else TARGET="$PROJECT_DIR/$DIST_DIR"
    fi
fi
validate_config "$SOURCE" "$TARGET"
if [[ -n ${JSON_DIR+x} ]]; then
    JSON_TARGET="$PROJECT_DIR/web/$JSON_DIR"
    json_parent=$(resolve_existing "$PROJECT_DIR/web")
    json_path_canonical=$(resolve_output "$JSON_TARGET")
    source_canonical=$(resolve_output "$SOURCE")
    target_canonical=$(resolve_output "$TARGET")
    icon_canonical=$(resolve_output "$PROJECT_DIR/icon")
    [[ $json_path_canonical == "$json_parent/$JSON_DIR" ]] || die 'JSON_DIR 的渠道根 web 必须是独立目录，不能通过软链接指向其他位置'
    [[ $json_path_canonical != "$source_canonical" && $source_canonical != "$json_parent/$JSON_DIR"/* && $json_path_canonical != "$icon_canonical" && $json_path_canonical != "$icon_canonical"/* ]] || die 'JSON_DIR 不能指向上游 icon 目录或其内部'
    [[ $json_path_canonical != "$target_canonical" ]] || die 'JSON_DIR 必须和 TARGET（图片目录）分开'
    [[ ! -L $JSON_TARGET && ( ! -e $JSON_TARGET || -d $JSON_TARGET ) ]] || die 'JSON 分发目录必须是独立目录，不能是软链接或文件'
    image_root_path=$(resolve_output "$PROJECT_DIR/dist")
    [[ $(resolve_output "$JSON_TARGET") != "$image_root_path" && $(resolve_output "$JSON_TARGET") != "$image_root_path"/* ]] || die 'JSON 渠道不能放在共享图片目录 dist 或它的子目录中'
fi
require_commands find sort cwebp dwebp webpinfo mktemp grep python3
# 入口前不预检选项：有输入时，真实 cwebp 会先校验并报告不兼容的选项。
if (( SKIP_WEBP == 0 )); then
    SOURCE=$(resolve_existing "$SOURCE")
fi
TARGET=$(resolve_output "$TARGET")
require_commands python3
validate_paths "$SOURCE" "$TARGET"

FAILURE_REPORT=""
if [[ -n $OPTIONS_FAILURE_REPORT ]]; then
    if [[ $OPTIONS_FAILURE_REPORT == /* ]]; then FAILURE_REPORT=$OPTIONS_FAILURE_REPORT
    else FAILURE_REPORT="$CALLER_PWD/$OPTIONS_FAILURE_REPORT"
    fi
    FAILURE_REPORT=$(resolve_output "$FAILURE_REPORT")
    [[ $FAILURE_REPORT != "$TARGET" && $FAILURE_REPORT != "$TARGET"/* && $FAILURE_REPORT != "$SOURCE" && $FAILURE_REPORT != "$SOURCE"/* ]] || die '--failure-report 不能指向源数据、分发目录或其内部'
    if [[ -e $FAILURE_REPORT || -L $FAILURE_REPORT ]]; then die "失败报告路径已存在，不覆盖：$FAILURE_REPORT"; fi
    mkdir -p -- "$(dirname -- "$FAILURE_REPORT")"
fi

for required in cwebp.sh json.sh; do
    [[ -f "$BUILD_SCRIPT_DIR/$required" && ! -L "$BUILD_SCRIPT_DIR/$required" ]] || die "缺少脚本：$BUILD_SCRIPT_DIR/$required"
done

# 新后端把成功产物保存在项目内专用工作区；发布前检查源未变、每张交付产物有匹配校验记录。
if (( SKIP_WEBP == 0 )); then
    [[ ! -L $SOURCE ]] || die '源目录不能是符号链接，以免跨运行改指向。'
    [[ $SKIP_WEBP == 0 ]] || die '--skip-existing 已弃用：默认不会重压缩已有 WebP。'
fi
PROJECT_REAL=$(cd -P -- "$PROJECT_DIR" && pwd -P)
if [[ -z $OPTIONS_FAILURE_REPORT ]]; then OPTIONS_FAILURE_REPORT="$CALLER_PWD/icon-proxy-failures.tsv"; fi
if [[ -n $OPTIONS_FAILURE_REPORT ]]; then
    if [[ $OPTIONS_FAILURE_REPORT == /* ]]; then report_path=$OPTIONS_FAILURE_REPORT
    else report_path="$CALLER_PWD/$OPTIONS_FAILURE_REPORT"
    fi
fi
# 在已有发布目录旁新建暂存目录，完成校验后再用同文件系统重命名换入；读者可见的切换由调用方协调。
mkdir -p -- "$(dirname -- "$TARGET")"
TARGET_PARENT=$(cd -P -- "$(dirname -- "$TARGET")" && pwd -P)
TARGET="$TARGET_PARENT/$(basename -- "$TARGET")"
validate_paths "$SOURCE" "$TARGET"
WORK="$PROJECT_REAL/.icon-proxy-build"
if [[ ${ICON_PROXY_USE_RESUMABLE:-1} == 1 ]]; then
    case "$TARGET/" in
        "$PROJECT_REAL/scripts/"*|"$PROJECT_REAL/icon/"*|"$WORK/"*) die 'TARGET 不能指向源数据、脚本或构建工作区' ;;
    esac
fi
[[ ! -L $WORK && ( ! -e $WORK || -d $WORK ) ]] || die "构建工作区不是独立目录：$WORK"
mkdir -p -- "$WORK"
STAGE="$TARGET_PARENT/.icon-proxy-stage.XXXXXX"
STAGE=$(mktemp -d "$STAGE")
CLEANUP_STAGE=$STAGE
CLEANUP_WORK=""
# 可选旧后端仍支持单独运行 cwebp.sh 回归，不参与默认 CLI。
if [[ ${ICON_PROXY_USE_RESUMABLE:-1} == 0 ]]; then
    [[ -z ${JSON_DIR+x} ]] || die '分离渠道的 JSON_DIR 需要可续跑转换后端；请启用默认 ICON_PROXY_USE_RESUMABLE=1'
    export ICON_PROXY_WORK="$WORK" ICON_PROXY_STAGE="$STAGE"
fi
cleanup() {
    # 可选旧流程的产物不跨轮复用；新流程的已验证输出在 CHECK_WORK 下，只准备发布的 STAGE 会清理。
    if [[ -n ${CLEANUP_STAGE:-} && $CLEANUP_STAGE == "$TARGET_PARENT/.icon-proxy-stage."* && -d $CLEANUP_STAGE && ! -L $CLEANUP_STAGE ]]; then rm -rf -- "$CLEANUP_STAGE"; fi
    if [[ -n ${CLEANUP_OLD:-} && $CLEANUP_OLD == "$TARGET_PARENT/.icon-proxy-old."* && -d $CLEANUP_OLD && ! -L $CLEANUP_OLD ]]; then rm -rf -- $CLEANUP_OLD; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
export LC_ALL=C
export ICON_PROXY_SOURCE="$SOURCE" ICON_PROXY_TARGET="$TARGET"
export ICON_PROXY_RENDER_TIMEOUT=${ICON_PROXY_RENDER_TIMEOUT:-$OPTIONS_RENDER_TIMEOUT}
export ICON_PROXY_RENDER_ATTEMPTS=${ICON_PROXY_RENDER_ATTEMPTS:-$OPTIONS_RENDER_ATTEMPTS}
FAILURE_REPORT=${report_path:-}
printf '项目：%s\n源目录：%s\n目标：%s\n' "$PROJECT_DIR" "$SOURCE" "$TARGET"
printf '暂存：%s\n复用工作目录：%s\n' "$STAGE" "$WORK"
start=$SECONDS
printf '\n[1/3] 转换图片\n'
if [[ ${ICON_PROXY_USE_RESUMABLE:-1} == 0 ]]; then
    export ICON_PROXY_STAGE="$STAGE" ICON_PROXY_WORK="$WORK" ICON_PROXY_OUTPUT_TARGET="$TARGET"
    export ICON_PROXY_SKIP_WEBP=$SKIP_WEBP ICON_PROXY_SKIP_REPORT=$FAILURE_REPORT
    check_encoder_options "$WORK"
    source "$BUILD_SCRIPT_DIR/cwebp.sh"
    source "$BUILD_SCRIPT_DIR/json.sh"
    build_images
elif [[ ${ICON_PROXY_USE_RESUMABLE:-1} == 1 ]]; then
    if [[ "${ICON_PROXY_USE_RESUMABLE:-1}" == 1 ]]; then
        export WEBP_QUALITY=$WEBP_QUALITY WEBP_METHOD=$WEBP_METHOD WEBP_LOSSLESS=$WEBP_LOSSLESS WEBP_MAX_SIDE=$WEBP_MAX_SIDE WEBP_SVG_MIN_SIZE=$WEBP_SVG_MIN_SIZE ALLOW_ICO=$ALLOW_ICO
    fi
    export RENDER_TIMEOUT=$ICON_PROXY_RENDER_TIMEOUT WORKERS=${ICON_PROXY_WORKERS:-2}
    # 编码参数从脚本已加载的配置导出，避免 CLI 继承到旧值。
    extra=()
    if [[ ${ICON_PROXY_ALLOW_STATIC_ICO:-0} == 1 ]]; then extra=(--allow-static-ico); fi
    status=0
    python3 "$BUILD_SCRIPT_DIR/lib/conversion_session.py" "$SOURCE" "$WORK" "$STAGE" --config "$CONFIG" "${extra[@]}" || status=$?
    if (( status != 0 )); then
        if [[ -s $WORK/failed.tsv ]]; then
            printf '失败项（处理后用相同命令续跑，已校验产物不会重渲染）：\n'
            head -n 25 "$WORK/failed.tsv"
            if [[ -n ${FAILURE_REPORT:-} ]]; then install -m 600 "$WORK/failed.tsv" "$FAILURE_REPORT"; fi
        fi
        exit "$status"
    fi
    python3 "$BUILD_SCRIPT_DIR/publish.py" "$SOURCE" "$WORK" "$TARGET" --config "$CONFIG" || die '发布校验失败；未替换旧 dist'
    exit 0
else
    die 'ICON_PROXY_USE_RESUMABLE 只能是 0 或 1'
fi

printf '\n[2/3] 生成图标集清单\n'
DEST="$STAGE"
MANIFEST_COUNT=0
build_manifests

printf '\n[3/3] 检查暂存产物\n'
require_commands python3
ICON_PROXY_PROJECT_DIR="$BUILD_PROJECT_DIR" ICON_PROXY_OUTPUT_TARGET="$TARGET" ICON_PROXY_TARGET="$STAGE" ICON_PROXY_VERIFY_PIXELS=0 \
    ICONSET_DIR="${ICONSET_DIR-.}" ICON_BASE_URL="$ICON_BASE_URL" PATH_SEGMENT_PREFIX="$PATH_SEGMENT_PREFIX" WEBP_MAX_SIDE="$WEBP_MAX_SIDE" \
    ICON_PROXY_VERIFIED_SOURCE="$SOURCE" ICON_PROXY_VERIFY_PIXELS=0 \
    python3 "$BUILD_SCRIPT_DIR/lib/verify.py" || die '暂存产物校验失败；尚未替换分发目录'
if [[ $ICON_TOTAL -ne $IMAGE_COUNT ]]; then
    if [[ -n $FAILURE_REPORT && -s $ICON_PROXY_SKIP_REPORT ]] && [[ $ICON_PROXY_SKIP_REPORT != "$FAILURE_REPORT" ]]; then
        if [[ -e $FAILURE_REPORT || -L $FAILURE_REPORT ]]; then die "失败报告写入前已出现同名文件，不覆盖：$FAILURE_REPORT"; fi
        cp -- "$ICON_PROXY_SKIP_REPORT" "$FAILURE_REPORT"
    fi
    if [[ $(<"$WORK/inventory-count") -ne $ICON_TOTAL ]]; then
        printf '错误：源目录在构建期间发生变化（初始 %s，本轮列表 %s）；请终止重叠的改写后重试。\n' "$(<"$WORK/inventory-count")" "$ICON_TOTAL" >&2
    fi
    die "有 $((ICON_TOTAL - IMAGE_COUNT)) 张图片被跳过；已通过校验的部分保留在暂存目录，尚未替换上一版分发。${FAILURE_REPORT:+报告：$FAILURE_REPORT}"
fi

# 再次确认换入的确实是本次暂存目录，绝不移动或删除 source。
[[ $STAGE == "$(dirname -- "$TARGET")/.icon-proxy-stage."* && -d $STAGE && ! -L $STAGE ]] || die '暂存目录路径异常'
validate_paths "$SOURCE" "$TARGET"
if [[ -e $TARGET || -L $TARGET ]]; then
    if [[ -L $TARGET || ! -d $TARGET || $(cd -P -- "$(dirname -- "$TARGET")" && pwd -P)/$(basename -- "$TARGET") != "$TARGET" ]]; then
        die '目标已不是独立的真实目录；拒绝替换'
    fi
    echo "将分发目录换入：$TARGET"
    # 在同一父目录用一个空目录作为旧版本的占位名，便于失败时恢复。
    OLD=$(mktemp -d "$(dirname -- "$TARGET")/.icon-proxy-old.XXXXXX")
    CLEANUP_OLD=$OLD
    if [[ -L $TARGET || ! -d $TARGET ]]; then die "目标已不是独立的真实目录；拒绝替换"; fi
    if replace_directory "$STAGE" "$TARGET" "$OLD"; then
        CLEANUP_STAGE=""
        STAGE=$OLD
        CLEANUP_OLD=$STAGE
    else
        if [[ -e $TARGET || -L $TARGET ]]; then
            if [[ $(resolve_existing "$TARGET" 2>/dev/null || true) == "$TARGET" ]]; then STAGE=$OLD; CLEANUP_STAGE=""; fi
        elif [[ -d $OLD ]] && [[ -z $(find "$OLD" -mindepth 1 -print -quit) ]]; then
            # 若旧版仍在目标且未移动，空占位名会被清理；只对真正已移出的旧版做恢复。
            rm -rf -- "$OLD"
            CLEANUP_OLD=""
        elif [[ -d $OLD ]]; then
            replace_directory "$OLD" "$TARGET" "$STAGE" || die "未能恢复旧目录，保留在：$OLD"
            CLEANUP_STAGE=""
        fi
        die '无法将新分发目录换入；旧版本已保留'
    fi
else
    echo "写入分发目录：$TARGET"
    replace_directory "$STAGE" "$TARGET" "$(dirname -- "$TARGET")/.unused-old"
    CLEANUP_STAGE=""
fi

printf '\n完成：%s 个图标，%s 个 JSON，用时 %ss。\n' "$IMAGE_COUNT" "$MANIFEST_COUNT" "$((SECONDS - start))"
printf '图片格式：WebP；URL 前缀：%s\n' "$ICON_BASE_URL"
