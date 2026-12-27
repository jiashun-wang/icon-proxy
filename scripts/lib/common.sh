#!/usr/bin/env bash
# 多个入口共享的配置、路径与 URL 规则；由各脚本加载，不单独执行。

die() {
    printf '错误：%s\n' "$*" >&2
    exit 1
}

warn() {
    printf '注意：%s\n' "$*" >&2
}

require_commands() {
    local command
    for command in "$@"; do
        command -v "$command" >/dev/null 2>&1 || die "缺少所需命令：$command"
    done
}

require_config() {
    [[ -f $1 && ! -L $1 && -r $1 ]] || die "无法读取配置文件：$1（应为常规文件）"
}

# 对两个位于已有父目录中的目录名执行重命名，不复制，不依赖 mv 特有选项。
# 这不是全局原子目录事务；失败时由调用端恢复旧目录。
rename_directory() {
    local source=$1 destination=$2
    python3 - "$source" "$destination" <<'PY'
import os, sys
src, dst = sys.argv[1:]
if not os.path.isabs(src) or not os.path.isabs(dst) or src == dst or os.path.dirname(src) != os.path.dirname(dst):
    raise SystemExit(f"源和目标必须是同一父目录下的两个绝对路径：{src} → {dst}")
if not os.path.isdir(src) or os.path.islink(src):
    raise SystemExit("源不是独立真实目录：" + src)
# os.rename 可把空目录替换为目标；仅允许跨到本次预分配的空占位目录。
if os.path.lexists(dst) and not (os.path.isdir(dst) and not os.path.islink(dst) and not os.listdir(dst) and ".icon-proxy-old." in os.path.basename(dst)):
    raise SystemExit("目标已存在：" + dst)
try:
    os.rename(src, dst)
except OSError as exc:
    raise SystemExit(f"无法重命名目录：{exc}")
PY
}

# 只换入独立真实目录：已有目标先重命名到同目录的旧版占位名；占位名必须为空目录。
replace_directory() {
    local incoming=$1 destination=$2 outgoing=$3
    if [[ -e $destination || -L $destination ]]; then
        [[ ! -L $destination && -d $destination ]] || die "拒绝替换非目录或软链接：$destination"
        [[ ! -L $outgoing && -d $outgoing ]] || die "旧版暂存不是独立目录：$outgoing"
        [[ -z $(find "$outgoing" -mindepth 1 -print -quit) ]] || die "旧版占位目录非空：$outgoing"
        rename_directory "$destination" "$outgoing" || die "无法移开旧分发目录：$destination"
    fi
    rename_directory "$incoming" "$destination"
}

# load_config 显式补默认值：自定义文件可只设置需要覆盖的项。
resolve_config() {
    local given=$1 parent=${2-}
    if [[ $given == /* ]]; then printf '%s\n' "$given"
    else printf '%s/%s\n' "$parent" "$given"
    fi
}

load_config() {
    # 清掉上一次的会话值；未设置项用默认，配置里显式写空值则保留空值以报错。
    local channel_old
    for channel_old in ${!ICON_CHANNEL_@}; do unset "$channel_old"; done
    declare -gA ICON_CHANNEL_BASE_URLS=()
    unset ICONSET_DIR ICON_BASE_URL PATH_SEGMENT_PREFIX DIST_DIR JSON_DIR ICON_CHANNEL_NAMED_BASES WEBP_LOSSLESS WEBP_QUALITY WEBP_METHOD WEBP_MAX_SIDE WEBP_SVG_MIN_SIZE ALLOW_ICO
    local active_config
    if [[ -n ${1-} ]]; then active_config=$1; else active_config=$CONFIG; fi
    # shellcheck disable=SC1090
    # 在这个 Bash 中，source 会为 -A 数组保留外层变量名；不要把它包进命令替换，否则会得到空数组。
    source "$active_config"
    # 每个渠道由 ICON_CHANNEL_<渠道>_BASE_URL 单独配置，不要在 Bash 函数里用 declare -A 赋值。
    local channel_variable channel_key channel_value channel_url_path
    local channel_names=()
    for channel_variable in ${!ICON_CHANNEL_@}; do
        [[ $channel_variable == ICON_CHANNEL_*_BASE_URL ]] || continue
        channel_key=${channel_variable#ICON_CHANNEL_}
        channel_key=${channel_key%_BASE_URL}
        channel_value=${!channel_variable}
        [[ -n $channel_key && $channel_key != *[[:cntrl:]]* ]] || die "无效的渠道名：$channel_key"
        channel_url_path=${channel_value#https://}
        channel_url_path=${channel_url_path%%/*}
        [[ $channel_value == https://* && $channel_value != */ && $channel_value != *[[:cntrl:]#?%\\]* && -n $channel_url_path && ! $channel_url_path =~ ^[^/@:]+:[^/:]+ ]] || die "$channel_variable 应为没有查询片段或转义符的 https:// 图片 URL 前缀"
        ICON_CHANNEL_BASE_URLS[$channel_key]=$channel_value
        channel_names+=("$channel_key")
    done
    if (( ${#channel_names[@]} > 0 )); then
        local joined_channels
        joined_channels=$(printf '%s\n' "${channel_names[@]}" | LC_ALL=C sort)
        for channel_key in $joined_channels; do
            if [[ -n ${PROJECT_DIR-} && ( ! -d $PROJECT_DIR/web/$channel_key || -L $PROJECT_DIR/web/$channel_key ) ]]; then die "渠道 $channel_key 须为 web/ 下已存在的独立文件夹，且变量名与该文件夹实际大小写一致"; fi
        done
        ICON_CHANNEL_NAMED_BASES=$joined_channels
    fi
    # 未指定 ICONSET_DIR（新默认）时，以 "." 表示相对于 ICON_BASE_URL 没有额外路径段。
    ICON_BASE_URL=${ICON_BASE_URL-https://raw.githubusercontent.com/Koolson/Qure/master}
    PATH_SEGMENT_PREFIX=${PATH_SEGMENT_PREFIX-}
    DIST_DIR=${DIST_DIR-dist}
    # 只有显式设置 JSON_DIR 才分渠道存储；未设置的旧配置/独立输出仍可在目标目录内自包含。
    # JSON_DIR 是 web/ 下的直接子目录名（配置 "github" 对应 web/github/），不放完整仓库路径。
    WEBP_LOSSLESS=${WEBP_LOSSLESS-0}
    WEBP_QUALITY=${WEBP_QUALITY-90}
    WEBP_METHOD=${WEBP_METHOD-6}
    WEBP_MAX_SIDE=${WEBP_MAX_SIDE-0}
    WEBP_SVG_MIN_SIZE=${WEBP_SVG_MIN_SIZE-512}
    ALLOW_ICO=${ALLOW_ICO-0}
}

validate_nonnegative_int() {
    local where=$1 value=$2 minimum=${3:-0} maximum=${4:-}
    local normalized=$value
    if [[ $normalized =~ ^[0-9]{1,10}$ ]]; then
        normalized=$((10#$normalized))
    else
        die "$where 必须是整数：$value"
    fi
    if [[ ${#normalized} -lt ${#minimum} ]]; then die "$where 必须不小于 $minimum"; fi
    if [[ ${#normalized} -eq ${#minimum} && $normalized != "$minimum" && ${normalized:0:1} -lt ${minimum:0:1} ]]; then
        die "$where 必须不小于 $minimum"
    fi
    if [[ -n $maximum ]]; then
        if [[ ${#normalized} -gt ${#maximum} ]]; then die "$where 必须不大于 $maximum"; fi
        if [[ ${#normalized} -eq ${#maximum} && ${normalized:0:1} -gt ${maximum:0:1} ]]; then
            die "$where 必须不大于 $maximum"
        fi
    fi
    printf -v "$where" '%d' "$normalized"
}

# 路径配置使用未编码的原名；URL 仅在各路径段生成时编码。
validate_path_component() {
    local where=$1 value=$2 allow_root=${3:-0} answer status ignore
    [[ -n $value ]] || die "$where 不能为空"
    # 用 Python 的 str.split 分隔路径段，不借用 shell 通配符的边界解析。
    status=0
    answer=$(ICON_CHECK="$value" ICON_ROOT="$allow_root" python3 - <<'PY'
import os, sys
v = os.environ["ICON_CHECK"]
if any(ord(c) < 32 or ord(c) == 127 for c in v):
    sys.exit(1)
if any(c in v for c in "#?\\"):
    sys.exit(2)
if v == "." or (os.environ.get("ICON_ROOT") == "1" and not v.startswith("/") and not v.endswith("/") and all(s not in {"", ".", ".."} for s in v.split("/"))):
    sys.exit(0)
if v.startswith("/") or v.endswith("/"):
    sys.exit(3)
if any(s in {"", ".", ".."} for s in v.split("/")):
    sys.exit(3)
PY
    ) || status=$?
    if (( status != 0 )); then
        case $status in
            1) die "$where 不能含换行符或控制字符" ;;
            2) die "$where 含无效的分发 URL 字符（#、?、%、反斜杠）" ;;
            *) die "$where 的 / 只能分隔非空、非 .、非 .. 的路径段" ;;
        esac
    fi
}

validate_url_prefix() {
    local host path scheme prefix_regex
    [[ -n $ICON_BASE_URL ]] || die 'ICON_BASE_URL 不能为空'
    [[ $ICON_BASE_URL != *[[:cntrl:]]* ]] || die 'ICON_BASE_URL 不能含换行符或控制字符'
    [[ $ICON_BASE_URL != *[#?%]* && $ICON_BASE_URL != *\\* ]] || die 'ICON_BASE_URL 含无效的分发 URL 字符（#、?、%、反斜杠）'
    prefix_regex='^([A-Za-z][A-Za-z0-9+.-]*)://([^/]+)(.*)$'
    if [[ $ICON_BASE_URL =~ $prefix_regex ]]; then
        scheme=${BASH_REMATCH[1]}
        host=${BASH_REMATCH[2]}
        path=${BASH_REMATCH[3]}
        [[ ${scheme,,} == http || ${scheme,,} == https ]] || die '请使用 http(s) URL、相对 URL 或站内路径'
        [[ -n $host && $host != *@* && $host != *:*:* ]] || die "无效的 ICON_BASE_URL：$ICON_BASE_URL"
        [[ $host =~ ^[^/:]+(:[0-9]+)?$ ]] || die "无效的主机名或端口：$host"
        [[ $path == "" || $path == /* ]] || die 'URL 主机后必须用 / 分隔目录'
        # 尾随 / 由生成的 URL 正常保留；只校验实际路径段。根级和自定义前缀均允许。
        prefix_path=${path#/}
        prefix_path=${prefix_path%/}
        if [[ -n $prefix_path ]]; then
            validate_path_component ICON_BASE_URL "$prefix_path" 0
        fi
    elif [[ $ICON_BASE_URL =~ ^[A-Za-z][A-Za-z0-9+.-]*: ]]; then
        die '请使用不含内嵌用户名/密码的 http(s) URL、相对 URL 或站内路径'
    else
        # scheme-relative URL 未声明 scheme，不适合作为固定的分发前缀。
        [[ $ICON_BASE_URL != //* ]] || die '请写出 /assets 之类的站内路径或完整的 https:// 前缀'
    fi
}

validate_config() {
    validate_nonnegative_int WEBP_LOSSLESS "$WEBP_LOSSLESS" 0 1
    validate_nonnegative_int WEBP_QUALITY "$WEBP_QUALITY" 0 100
    validate_nonnegative_int WEBP_METHOD "$WEBP_METHOD" 0 6
    validate_nonnegative_int WEBP_MAX_SIDE "$WEBP_MAX_SIDE" 0 100000
    validate_nonnegative_int WEBP_SVG_MIN_SIZE "$WEBP_SVG_MIN_SIZE" 0 100000
    validate_nonnegative_int ALLOW_ICO "$ALLOW_ICO" 0 1
    [[ -n ${DIST_DIR-} ]] || die 'DIST_DIR 不可为空'
    [[ $DIST_DIR != *[[:cntrl:]]* ]] || die 'DIST_DIR 不能含换行符或控制字符'
    if [[ -n ${JSON_DIR+x} ]]; then
        [[ -n $JSON_DIR ]] || die 'JSON_DIR 不可为空；不要分渠道时删除该设置'
        [[ $JSON_DIR != *[[:cntrl:]]* ]] || die 'JSON_DIR 不能含换行符或控制字符'
        validate_path_component JSON_DIR "$JSON_DIR"
        [[ $JSON_DIR != */* && $JSON_DIR != . && $JSON_DIR != .. ]] || die 'JSON_DIR 必须是渠道根下的直接子目录名，不能含 /、. 或 ..'
        [[ $JSON_DIR != .* ]] || die 'JSON_DIR 不能以点开头（不要选隐藏或暂存目录）'
        local fixed_json_path=$PROJECT_DIR/web/$JSON_DIR
        if [[ -n ${ICON_PROXY_PROJECT_DIR-} || -n ${PROJECT_DIR-} ]]; then
            local project=${ICON_PROXY_PROJECT_DIR:-${PROJECT_DIR-}}
            local dist_path=${DIST_DIR}
            [[ $dist_path == /* ]] || dist_path="$project/$dist_path"
            local canonical_json_path canonical_dist_path
            canonical_json_path=$(resolve_output "$fixed_json_path")
            canonical_dist_path=$(resolve_output "$dist_path")
            # JSON 在 web/ 下、图片在自己的目录；禁止相同最终目录名，绝不把清单和图片写给同一路径。
            local dist_leaf=${canonical_dist_path##*/}
            local json_check_code=0
            if [[ $JSON_DIR == "$dist_leaf" ]]; then json_check_code=1; fi
            if (( json_check_code == 1 )); then die 'JSON_DIR 必须和 DIST_DIR（图片目录）分开'; fi
            # 渠道路径须留在项目内，不能借父级软链接转到其他位置。
            local project_real web_parent_real
            project_real=$(cd -P -- "$PROJECT_DIR" && pwd -P)
            web_parent_real=$(resolve_existing "$project_real/web")
            local expected_parent="$project_real/web"
            local json_candidate="$web_parent_real/$JSON_DIR"
            local json_check_status
            ICON_PROJECT_FOR_CHECK="$project_real" ICON_DIST_FOR_CHECK="$canonical_dist_path" ICON_JSON_FOR_CHECK="$json_candidate" python3 - <<'PY'
import os, sys
project = os.environ["ICON_PROJECT_FOR_CHECK"]
web = os.path.join(project, "web")
json_path = os.environ["ICON_JSON_FOR_CHECK"]
dist_path = os.environ["ICON_DIST_FOR_CHECK"]
if os.path.realpath(web) != web:
    sys.exit(3)
if os.path.islink(json_path) or not os.path.isdir(json_path):
    sys.exit(4)
if os.path.normpath(json_path) != json_path:
    sys.exit(5)
if os.path.exists(dist_path) and os.path.samefile(json_path, dist_path):
    sys.exit(6)
if not os.path.exists(dist_path) and json_path == os.path.normpath(dist_path):
    sys.exit(6)
PY
            json_check_status=$?
            if (( json_check_status == 6 )); then die 'JSON_DIR 必须和 DIST_DIR（图片目录）分开'; fi
            if (( json_check_status != 0 )); then die 'JSON_DIR 必须是项目 web 下的独立实目录，不能通过软链接指向其他位置'; fi
        fi
    fi
    if [[ -n ${ICONSET_DIR+x} ]]; then
        validate_path_component ICONSET_DIR "$ICONSET_DIR" 1
        [[ $ICONSET_DIR != /* ]] || die 'ICONSET_DIR 应是相对仓库根目录的路径'
    fi
    validate_url_prefix
    local tag=$PATH_SEGMENT_PREFIX
    if [[ -n $tag ]]; then
        validate_path_component PATH_SEGMENT_PREFIX "$tag"
        [[ $tag != */* ]] || die 'PATH_SEGMENT_PREFIX 必须是单个路径段，不能含 /'
        [[ $tag != [.]* ]] || die 'PATH_SEGMENT_PREFIX 不能以点开头，避免生成隐藏 JSON'
        path_segment "$tag" || die '路径前缀无法转换为有效的 JSON 文件名'
    fi
    [[ $DIST_DIR != *[[:cntrl:]]* ]] || die 'DIST_DIR 不能含换行符或控制字符'
    if [[ -n ${ICON_PROXY_STAGE-} ]]; then
        [[ $ICON_PROXY_STAGE != *[[:cntrl:]]* ]] || die '暂存路径不能含换行符或控制字符'
    fi
}

resolve_existing() {
    local path=$1
    [[ -d $path ]] || die "目录不存在：$path"
    (CDPATH= cd -P -- "$path" && pwd -P)
}

resolve_output() {
    local path=$1 parent leaf
    [[ $path != */ ]] || die '输出目录不能以 / 结尾；请指定实际目录名'
    parent=$(dirname -- "$path")
    leaf=$(basename -- "$path")
    [[ $leaf != . && $leaf != .. && $leaf != / ]] || die "无效的输出目录：$path"
    # 仅解析已有父目录；不创建目录，也不沿目标本身的软链接写入。
    printf '%s/%s\n' "$(resolve_existing "$parent")" "$leaf"
}

# 比较物理目录；禁止任一目录为另一方的祖先（包括同一目录）。
validate_paths() {
    local source=$1 target=$2
    [[ $target != "$source" && $target != "$source"/* && $source != "$target"/* ]] || die '源目录与输出目录不能相同、互为子目录，或通过软链接指向同一位置'
}

# 目录名本身不加 %2F；按 UTF-8 字节转成 RFC 3986 路径段，处理空白、中文、#/？和百分号。
url_path_segment() {
    local value=$1 percent
    [[ $value != *[[:cntrl:]]* ]] || return 1
    percent=$(ICON_SEGMENT="$value" python3 - <<'PY'
import os
encoded = os.environ["ICON_SEGMENT"].encode("utf-8")
if any(x < 32 or x == 127 for x in encoded):
    raise SystemExit(1)
safe = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~!$&'()*+,;=:@"
print("".join(chr(x) if x in safe else f"%{x:02X}" for x in encoded))
PY
    ) || return 1
    [[ -n $percent && $percent != */* ]] || return 1
    printf '%s\n' "$percent"
}

# 前缀可含多个目录段，每段单独保留斜线；查询参数或片段本身不允许。
public_url() {
    local prefix=$1 path=$2 leaf=$3
    local encoded suffix=''
    [[ $prefix != *[[:cntrl:]]* && $path != *[[:cntrl:]]* && $leaf != *[[:cntrl:]]* ]] || return 1
    [[ $prefix != */ && -n $path && $path != /* ]] || return 1
    encoded=${path%/}
    [[ -n $encoded ]] || return 1
    # 按 UTF-8 编码每个留作 URL 的目录字符，只有 '/' 保持为路径分隔符。
    encoded=$(ICON_PATH="$encoded" python3 - <<'PY'
import os
v = os.environ["ICON_PATH"].encode("utf-8")
if any(x < 32 or x == 127 for x in v):
    raise SystemExit(1)
safe = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~!$&'()*+,;=:@/"
print("".join(chr(x) if x in safe else f"%{x:02X}" for x in v))
PY
    ) || return 1
    suffix="/$(url_path_segment "$leaf")" || return 1
    printf '%s/%s%s\n' "$prefix" "$encoded" "$suffix"
}

# JSON 文件名的实体部分，以 .json 结尾；避免 '/' 和大小写折叠造成清单名冲突。
path_segment() {
    local source=$1 result
    result=$(ICON_SEGMENT="$source" python3 - <<'PY'
import os
value = os.environ["ICON_SEGMENT"]
if any(ord(c) < 32 for c in value):
    raise SystemExit(1)
# . 用于名称内的字面点，_2E 是 JSON 名由 . 变成的字面下划线；大小写共享编码避免碰撞。
chars = "abcdefghijklmnopqrstuvwxyz0123456789_-"
print("".join(c if c in chars else "_" + "".join(f"{b:02X}" for b in c.encode("utf-8")) for c in value))
PY
    ) || return 1
    [[ -n $result && $result != . && $result != .. && $result != *[[:space:]] ]] || return 1
    printf '%s.json\n' "$result"
}

check_encoder_options() {
    local probe=$1/encoder-options.webp sample=$1/svg-sample.png
    # 只用完全合成的 1×1 像素检查参数，不写入待发布目录。
    magick -size 1x1 xc:none "PNG32:$sample" || die '无法创建 cwebp 合成校验用图片（需要支持 PNG 的 ImageMagick）'
    encoder_command "$probe" "$sample" >"$1/cwebp-check.out" 2>"$1/cwebp-check.err" || {
        cat "$1/cwebp-check.err" >&2
        die 'cwebp 无法用当前配置探测合成图片'
    }
    rm -f -- "$probe" "$sample"
    printf '编码设置：quality=%s，method=%s，lossless=%s，alpha_q=100，栅格不改原分辨率%s；SVG 矢量化最小最长边：%spx\n' \
        "$WEBP_QUALITY" "$WEBP_METHOD" "$WEBP_LOSSLESS" "$( (( WEBP_MAX_SIDE > 0 )) && printf '；仅限最大边为 %spx 的缩放' "$WEBP_MAX_SIDE" || true )" "$WEBP_SVG_MIN_SIZE"
    printf 'CWebP：%s\n' "$(cwebp -version)"
}

encoder_command() {
    local output=$1 input=$2
    [[ -s $input ]] || die "没有可探测或可转换的图片像素：$input"
    local -a args=(-quiet -metadata none -mt)
    if (( WEBP_LOSSLESS )); then
        args+=(-lossless -z 6 -exact)
    else
        args+=(-q "$WEBP_QUALITY" -m "$WEBP_METHOD" -alpha_q 100 -sharp_yuv)
    fi
    if (( WEBP_MAX_SIDE > 0 )); then args+=(-resize "$WEBP_MAX_SIDE" "$WEBP_MAX_SIDE"); fi
    CWEBP="$input" CWEBP_OUTPUT="$output" CWEBP_ARGS="${args[*]}" cwebp "${args[@]}" "$input" -o "$output"
}
