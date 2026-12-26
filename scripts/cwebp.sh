#!/usr/bin/env bash
# 由 build.sh 调用：逐张转换，保留与 iconset 相对的路径及文件扩展名以外的名称。
set -Eeuo pipefail

# 放在临时目录，encode_one 在同一张图的命令结束后收集详细错误。
ICON_ERRORS="${ICON_PROXY_WORK:-$WORK}/errors"
: >"$ICON_ERRORS"
IMAGE_COUNT=0
ICON_DONE=0
ICON_RENDERER_PROVED=0
ICON_RENDER_WARNED=0
ICON_RENDER_TIMEOUT=${ICON_PROXY_RENDER_TIMEOUT:-30}
ICON_RENDER_ATTEMPTS=${ICON_PROXY_RENDER_ATTEMPTS:-2}
ICON_SKIP_REPORT=${ICON_PROXY_SKIP_REPORT:-}
if ! [[ $ICON_RENDER_TIMEOUT =~ ^[0-9]{1,4}$ ]] || (( 10#$ICON_RENDER_TIMEOUT < 1 || 10#$ICON_RENDER_TIMEOUT > 3600 )); then
    die 'ICON_PROXY_RENDER_TIMEOUT 必须是 1..3600 的整数秒'
fi
if ! [[ $ICON_RENDER_ATTEMPTS =~ ^[0-9]{1,2}$ ]] || (( 10#$ICON_RENDER_ATTEMPTS < 1 || 10#$ICON_RENDER_ATTEMPTS > 10 )); then
    die 'ICON_PROXY_RENDER_ATTEMPTS 必须是 1..10 的整数'
fi
ICON_RENDER_TIMEOUT=$((10#$ICON_RENDER_TIMEOUT))
ICON_RENDER_ATTEMPTS=$((10#$ICON_RENDER_ATTEMPTS))
SCRIPT_DIR=$(CDPATH= cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)

on_error() {
    local status=$? line=$1
    printf '错误：%s 的第 %s 行失败（退出状态 %s）；已产生的分发目录不会被替换。\n' "${ICON_CURRENT:-转换器}" "$line" "$status" >&2
    if [[ -s $ICON_ERRORS ]]; then
        tail -n 3 "$ICON_ERRORS" >&2
    fi
    # 杀掉仍存活的后代，防止错误之后继续写到分发目录。
    jobs -p >/dev/null 2>&1 && kill $(jobs -p) 2>/dev/null || true
    exit "$status"
}
trap 'on_error $LINENO' ERR
trap 'exit 130' INT TERM HUP

supports() {
    case "${1,,}" in
        jpg|jpeg|jpe|png|apng|gif|webp|svg|svgz|bmp|dib|ico|cur|tif|tiff|avif|heic|heif) return 0 ;;
        *) return 1 ;;
    esac
}

# 从源目录迭代写入 NUL 列表；保留文件名空格、中文、+ 等，拒绝符号链接和非图片资源。
list_images() {
    python3 - "$ICON_PROXY_SOURCE" "$ICON_PROXY_SKIP_WEBP" "$ICON_PROXY_WORK" <<'PY'
from pathlib import Path
import os
import sys

root = Path(sys.argv[1]); skip_links = int(sys.argv[2]); report = Path(sys.argv[3])
supported = {".jpg", ".jpeg", ".jpe", ".png", ".apng", ".gif", ".webp", ".svg", ".svgz", ".bmp", ".dib", ".ico", ".cur", ".tif", ".tiff", ".avif", ".heic", ".heif"}

def walk(base, rel=()):
    # scandir 不需要图片目录条目先排序，单个根内部的目录本身也不得是链接；不跟随源目录内链接。
    with os.scandir(base) as entries:
        for e in sorted(entries, key=lambda p:p.name):
            if e.name.startswith("."):
                continue
            name = rel + (e.name,)
            key = "/".join(name)
            if e.is_symlink():
                if e.is_dir(follow_symlinks=True) or skip_links:
                    raise ValueError(f"不支持的源文件或目录软链接：{key}")
                yield name
            elif e.is_dir(follow_symlinks=False):
                yield from walk(e.path, name)
            elif e.is_file(follow_symlinks=False):
                yield name

try:
    count = 0
    with open(report / "source-list", "wb") as out:
        for rel in walk(root):
            if "." not in rel[-1] or rel[-1].startswith("."):
                raise ValueError(f"不是带扩展名的图片：{'/'.join(rel)}")
            extension = "." + rel[-1].rsplit(".", 1)[1].lower()
            if extension not in supported:
                raise ValueError(f"不支持的图片或包含非图片文件：{'/'.join(rel)}")
            out.write(("/".join(rel)).encode("utf-8", "surrogateescape") + b"\0")
            count += 1
    (report / "inventory-count").write_text(str(count), encoding="ascii")
    print(f"发现 {count} 个带扩展名的源文件。")
except (OSError, ValueError) as e:
    print(e, file=sys.stderr); raise SystemExit(1)
PY
}

decode_check() {
    local image=$1 format header
    # 检查静态或动画整个 WebP bitstream；避免只验证文件头和容器。
    [[ -s $image ]] || { printf 'WebP 输出文件不存在或为空：%s\n' "$image" >&2; return 1; }
    header=$(LC_ALL=C od -An -tx1 -N 12 -- "$image") || return 1
    header=${header//[[:space:]]/}
    if [[ ${header:0:8} != 52494646 || ${header:16:8} != 57454250 || ${#header} != 24 ]]; then
        printf 'WebP 文件头检查失败：%s（%q）\n' "$image" "$header" >&2
        return 1
    fi
    if ! webpinfo -quiet "$image" >"$ICON_PROXY_WORK/webpinfo.out" 2>&1; then
        printf 'WebP 位流检查失败：%s\n' "$image" >&2
        sed -n '1,8p' "$ICON_PROXY_WORK/webpinfo.out" >&2
        return 1
    fi
}

encode_one() {
    local relative=$1 target=$2 extension base output temp decoded ext
    extension=${relative##*.}
    base="$ICON_PROXY_WORK/input.${extension,,}"
    output="$STAGE/$target"
    temp="$ICON_PROXY_WORK/encoded.webp"
    decoded="$ICON_PROXY_WORK/decoded.png"
    ICON_CURRENT="转换 $relative"

    mkdir -p -- "$(dirname -- "$output")"
    : >"$ICON_ERRORS"
    local render_failed=0
    if [[ ${extension,,} == webp ]]; then
        # 已经是 WebP 时保留原字节；不把已采用的高质量/无损图片再次有损压缩。
        cp -- "$SOURCE/$relative" "$output"
    else
        # 重跑前清除本次暂存中同名的旧图，压缩错误时不会误交旧产物。
        rm -f -- "$output"
        rm -f -- "$temp"
        case "${extension,,}" in
            svg|svgz)
                # 保留原尺寸；先渲染至 PNG 保留透明度，再交给 cwebp 做与栅格输入一致的编码。
                require_commands rsvg-convert magick
                if [[ ${ICON_RENDERER_PROVED:-0} != 1 ]]; then
                    printf 'SVG 渲染与 WebP 检查：\n'
                    rsvg-convert --version
                    magick -version | head -n 1
                    ICON_RENDERER_PROVED=1
                fi
                rm -f -- "$base" "$decoded"
                rs_errors="$WORK/render.errors"
                local -a render_args=(--keep-image-data)
                if (( WEBP_MAX_SIDE > 0 )); then
                    # 让 librsvg 直接按矢量渲染到约束尺寸，避免放大或重复缩放。
                    render_args+=(--width "$WEBP_MAX_SIDE" --height "$WEBP_MAX_SIDE")
                fi
                if python3 "$SCRIPT_DIR/lib/run_limited.py" --timeout "$ICON_RENDER_TIMEOUT" --attempts "$ICON_RENDER_ATTEMPTS" \
                    --label "SVG 渲染：$relative" --stderr "$rs_errors" -- \
                    rsvg-convert "${render_args[@]}" --format png --output "$decoded" -- "$SOURCE/$relative" \
                    >"$WORK/render.out" 2>"$WORK/render.err"; then
                    if [[ ! -s $decoded ]]; then
                        printf 'SVG 渲染未生成可读取的 PNG：%s\n' "$relative" >> "$ICON_ERRORS"
                        render_failed=1
                    else
                        encoder_command "$temp" "$decoded" >"$WORK/cwebp.out" 2>"$WORK/cwebp.err" || render_failed=1
                    fi
                else
                    cat "$WORK/render.err" "$rs_errors" >>"$ICON_ERRORS"
                    render_failed=1
                fi
                ;;
            ico)
                require_commands magick
                # ICO 容器中读取每个尺寸层，逐层解码后按像素面积选最大者（同大小取较大色深）。
                local ico_index=0 ico_size ico_depth ico_best_size='' ico_best_depth io_width io_height
                local ico_width=0 ico_height=0
                local ico_winner_column='0' ico_winner_size=1
                local -a ico_metrics=()
                while read -r io_width io_height ico_depth; do
                    if [[ ! $io_width =~ ^[0-9]+$ || ! $io_height =~ ^[0-9]+$ || ! $ico_depth =~ ^[0-9]+$ ]]; then
                        printf 'ICO 图层信息无法解析：%s\n' "$relative" >>"$ICON_ERRORS"
                        return 1
                    fi
                    ico_size=$((io_width * io_height))
                    if [[ -z $ico_best_size || $ico_size -gt $ico_best_size || ($ico_size -eq $ico_best_size && $ico_depth -gt $ico_best_depth) ]]; then
                        ico_best_size=$ico_size
                        ico_best_depth=$ico_depth
                        ico_winner_column=$ico_index
                        ico_width=$io_width
                        ico_height=$io_height
                    fi
                    ico_index=$((ico_index + 1))
                done < <(magick identify -quiet -format '%w %h %z\n' "$SOURCE/$relative")
                if [[ -z $ico_best_size ]]; then
                    printf 'ICO 无可用图层：%s\n' "$relative" >>"$ICON_ERRORS"
                    return 1
                fi
                ico_winner_size=$ico_index
                if (( ico_winner_size > 1 && ALLOW_ICO != 1 )); then
                    die "多尺寸 ICO 可能在发布为单个 WebP 后丢失尺寸：$relative。确认只保留最大一帧，请在配置内设置 ALLOW_ICO=1"
                fi
                # 保持 ICO 原生几何与 alpha；只交付选中的单层静态图标。
                if magick -quiet "$SOURCE/$relative[$ico_winner_column]" -background none -alpha on \
                    -strip "PNG32:$decoded" >"$WORK/magick.out" 2>"$WORK/magick.err" </dev/null && [[ -s $decoded ]]; then
                    printf 'ICO 转静态 WebP：%s 选用 %sx%s 的一层（共 %s 层）。\n' "$relative" "$ico_width" "$ico_height" "$ico_winner_size"
                    encoder_command "$temp" "$decoded" >"$WORK/cwebp.out" 2>"$WORK/cwebp.err" || render_failed=1
                else
                    cat "$WORK/magick.err" >> "$ICON_ERRORS"
                    render_failed=1
                fi
                ;;
            cur)
                die "不支持将 Windows 光标转换为静态图标：$relative"
                ;;
            *)
                require_commands magick
                # WebP 走字节保留；其他格式先在同一色彩与 alpha 空间内解成普通 PNG。
                # 不修改已解码图的图像尺寸；不要转换到-8 或限制色盘。
                # 用单个 ImageMagick 进程解码为带 alpha 的 PNG；stdin 明确指向 /dev/null，防止解码器误把终端当输入。
                # 透明通道原样保留，输出仅在本次工作区。
                if ICON_INPUT="$SOURCE/$relative" ICON_DECODED="$decoded" ICON_RENDER_TIMEOUT="$ICON_RENDER_TIMEOUT" ICON_EXTENSION="${extension,,}" python3 - <<'PY' 2>"$WORK/magick.err"
from pathlib import Path
import os, signal, subprocess, sys
source = os.environ["ICON_INPUT"]
output = Path(os.environ["ICON_DECODED"])
args = ["magick", "-quiet", "-define", "png:exclude-chunks=date,time", source,
        "-background", "none", "-alpha", "on", "-strip", "PNG32:" + str(output)]
proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
try:
    _, err = proc.communicate(timeout=float(os.environ["ICON_RENDER_TIMEOUT"]))
except subprocess.TimeoutExpired:
    os.killpg(proc.pid, signal.SIGTERM); _, err = proc.communicate()
    sys.stderr.buffer.write(err); print(f"栅格解码超时：{source}", file=sys.stderr); raise SystemExit(1)
if proc.returncode or not output.is_file():
    sys.stderr.buffer.write(err); print(f"栅格解码失败（{proc.returncode}）：{source}", file=sys.stderr); raise SystemExit(1)
# 以成功解码的 PNG 为探针输入；不重读源格式或依赖与文件路径混合的 stdout。
probe = ["magick", "-quiet", str(output), "-alpha", "extract", "-format", "%[min] %[max]", "info:"]
try:
    probe_run = subprocess.run(probe, stdin=subprocess.DEVNULL, capture_output=True, timeout=float(os.environ["ICON_RENDER_TIMEOUT"]))
except subprocess.TimeoutExpired:
    print(f"读取 alpha 超时：{source}", file=sys.stderr); raise SystemExit(1)
if probe_run.returncode:
    sys.stderr.buffer.write(probe_run.stderr); print(f"读取 alpha 失败：{source}", file=sys.stderr); raise SystemExit(1)
try:
    min_raw, max_raw = map(int, probe_run.stdout.decode("ascii", "strict").split())
    if min_raw == max_raw == 65535:
        minimum, maximum = 1.0, 1.0
    elif min_raw == 0 and max_raw in {0, 65535}:
        minimum, maximum = 0.0, float(max_raw == 65535)
    else:
        raise ValueError("alpha 探针的结果超出允许范围")
except (UnicodeError, ValueError) as exc:
    sys.stderr.buffer.write(probe_run.stderr); print(f"读取 alpha 失败：{source}：{exc}", file=sys.stderr); raise SystemExit(1)
if float(minimum) == 1 and float(maximum) == 1 and os.environ["ICON_EXTENSION"] not in {"png", "apng"}:
    # 确认整图无透明像素后，其他格式可改存 24 位 PNG；PNG/APNG 继续保留本来的色型。
    output.with_suffix(".opaque.png").unlink(missing_ok=True)
    opaque = output.with_suffix(".opaque.png")
    subprocess.run(["magick", str(output), "-alpha", "off", "PNG24:" + str(opaque)], stdin=subprocess.DEVNULL, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    opaque.replace(output)
PY
                then
                    ext=PNG32
                else
                    cat "$WORK/magick.err" >>"$ICON_ERRORS"
                    render_failed=1
                fi
                if (( render_failed == 0 )) && [[ -s $decoded ]]; then
                    encoder_command "$temp" "$decoded" >"$WORK/cwebp.out" 2>"$WORK/cwebp.err" || render_failed=1
                else
                    render_failed=1
                fi
                ;;
        esac
        if (( render_failed == 1 )) || [[ ! -s $temp ]]; then
            if [[ ! -s $temp ]] && [[ -f $WORK/cwebp.err ]]; then cat "$WORK/cwebp.err" >>"$ICON_ERRORS"; fi
            rm -f -- "$temp" "$decoded" "$output"
            return 1
        fi
        if ! decode_check "$temp" 2>>"$ICON_ERRORS"; then
            printf 'WebP 编码校验失败：%s\n' "$relative" >>"$ICON_ERRORS"
            rm -f -- "$temp" "$decoded" "$output"
            return 1
        fi
        # 只有编码后的自验通过，才把本次工作文件移到暂存目录。
        /bin/mv -f -- "$temp" "$output" || return 1
    fi
    if [[ ${extension,,} == webp ]]; then
        if ! decode_check "$output" 2>>"$ICON_ERRORS"; then
            printf 'WebP 编码校验失败：%s\n' "$relative" >>"$ICON_ERRORS"
            rm -f -- "$output"
            return 1
        fi
    fi
    rm -f -- "$temp" "$base" "$decoded" "$WORK/magick.err" "$WORK/cwebp.err" "$WORK/render.err"
}

build_images() {
    local relative list=$ICON_PROXY_WORK/source-list report=${ICON_SKIP_REPORT:-} detail
    local -a images=() skipped=()
    local -A outputs=()
    # 源列表由 Python 直接写入工作区，mapfile 不等待交互终端，也不会把文件名中的换行当分隔。
    list_images || die '无法读取源目录或图片清单。'
    mapfile -d '' -t images < "$list"
    [[ -r $ICON_PROXY_WORK/inventory-count ]] || die '无法读取源目录。'
    IMAGE_COUNT=${#images[@]}
    if (( IMAGE_COUNT == 0 )); then die "没有可转换的图片：$SOURCE"; fi
    [[ -z $report ]] || printf '源图片\t错误\n' >"$report"
    for relative in "${images[@]}"; do
        ICON_CURRENT="转换 $relative"
        target_relative="${relative%.*}.webp"
        # 两个上游格式映射到同一 stem 时，不要用第二个替换第一个；variant 仅用于输出路径。
        if [[ -n ${outputs[$target_relative]-} ]]; then
            target_relative="${relative%.*}.variant-${ICON_DONE}.webp"
            if [[ -n ${outputs[$target_relative]-} ]]; then
                printf '错误：变体目标名仍冲突：%s\n' "$target_relative" >&2
                exit 1
            fi
        fi
        outputs[$target_relative]=$relative
        if ! ( encode_one "$relative" "$target_relative" ); then
            skipped+=("$relative")
            printf '警告：跳过损坏或渲染超时的图片，其他图片继续：%s\n' "$relative" >&2
            if [[ -n $report ]]; then
                detail=$(tr '\r\n\t' '   ' <"$ICON_ERRORS")
                detail=${detail:-'图片读取或编码失败；请查看构建日志'}
                printf '%s\t%s\n' "$relative" "$detail" >>"$report"
            fi
            if (( ICON_RENDER_WARNED == 0 )); then
                printf '注意：上述跳过原因写入报告；若报告没有失败详情，请在项目根目录用新进程运行 make。\n' >&2
                ICON_RENDER_WARNED=1
            fi
            continue
        fi
        ICON_DONE=$((ICON_DONE + 1))
        printf '  [%d/%d] %s\n' "$ICON_DONE" "$IMAGE_COUNT" "$relative"
    done
    printf '\n本轮成功渲染：%d / %d 张源图片；跳过：%d 张。' "$ICON_DONE" "$IMAGE_COUNT" "${#skipped[@]}"
    if (( ${#skipped[@]} > 0 )); then
        printf '\n跳过列表（已有分发目录未更新；处理失败项后完整重跑）：\n'
        printf '  %s\n' "${skipped[@]}"
        [[ -z $report ]] || printf '\n失败报告：%s\n' "$report"
    fi
    printf '\n'
    ICON_TOTAL=$IMAGE_COUNT
    IMAGE_COUNT=$ICON_DONE
    export IMAGE_COUNT ICON_TOTAL
}
