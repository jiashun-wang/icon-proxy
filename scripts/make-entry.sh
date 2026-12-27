#!/usr/bin/env bash
# 由根目录 Makefile 调用；由 SHELL 指定的 Bash 运行，不依赖 macOS 自带的 Bash 3.2。
set -Eeuo pipefail
SCRIPT_DIR=$(CDPATH= cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
PROJECT_DIR=$(CDPATH= cd -P -- "$SCRIPT_DIR/.." && pwd -P)
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

abs_path() {
    case $1 in /*) printf '%s\n' "$1" ;; *) printf '%s/%s\n' "$PWD" "$1" ;; esac
}

fail_usage() {
    die '用法：make {all|build|verify|test|clean|help} [SOURCE=路径] [TARGET=路径] [CONFIG=路径] [VERIFY_PIXELS=1]'
}
CONFIG_OPTION=""
TARGET_OPTION=""
SOURCE_OPTION=""
BUILD_OPTIONS=()
VERIFY_OPTIONS=()
REWRITE_CLI=()
case ${1-} in
    smoke-tests|tests)
        full_suite=0
        [[ $1 == tests ]] && full_suite=1
        shift
        [[ $# -eq 0 ]] || die 'make test 不接受额外命令行参数'
        if (( BASH_VERSINFO[0] < 4 )); then
            candidates=()
            if [[ -n ${BASH_FOR_TESTS-} ]]; then candidates+=("$BASH_FOR_TESTS"); fi
            candidates+=(/opt/homebrew/bin/bash /usr/local/bin/bash)
            for candidate in "${candidates[@]}"; do
                if [[ -n $candidate && -x $candidate ]]; then
                    version=$("$candidate" -c 'printf "%s.%s\n" "${BASH_VERSINFO[0]}" "${BASH_VERSINFO[1]}"' 2>/dev/null) || continue
                    IFS=. read -r major minor <<< "$version"
                    if [[ $major =~ ^[0-9]+$ && $minor =~ ^[0-9]+$ ]] && (( major > 4 || (major == 4 && minor >= 3) )); then
                        exec "$candidate" "$0" tests
                    fi
                fi
            done
            die '没有找到 Bash 4.3+：请先安装支持的 Bash（macOS 可用 Homebrew），或设置 BASH_FOR_TESTS 为其路径'
        fi
        if [[ -z ${PYTHON-} ]]; then PYTHON=python3; fi
        if (( full_suite == 1 )); then
            "${BASH:-bash}" "$SCRIPT_DIR/tests/regression.sh" || exit $?
        fi
        exec "$PYTHON" "$SCRIPT_DIR/tests/validate_artifacts.py" "$PROJECT_DIR"
        ;;
    build|verify|clean|rewrite-json) action=$1; shift ;;
    *) fail_usage ;;
esac
while [[ $# -gt 0 ]]; do
    case $1 in
        --config|--target|--source|--render-timeout|--render-attempts|--failure-report|--channel)
            [[ $# -gt 1 && -n $2 ]] || die "$action 的 $1 不可为空"
            case $1 in
                --config) CONFIG_OPTION=$2 ;;
                --target) TARGET_OPTION=$2 ;;
                --source) SOURCE_OPTION=$2 ;;
                --render-timeout) BUILD_OPTIONS+=(--render-timeout "$2") ;;
                --render-attempts) BUILD_OPTIONS+=(--render-attempts "$2") ;;
                --failure-report) BUILD_OPTIONS+=(--failure-report "$2") ;;
                --channel)
                    [[ $action == build || $action == verify ]] || die '--channel 仅用于 build 或 verify'
                    if [[ $action == build ]]; then BUILD_OPTIONS+=(--channel "$2"); else VERIFY_OPTIONS+=(--channel "$2"); fi
                    ;;
            esac
            shift 2
            ;;
        --old-base-url|--old-iconset-dir|--old-prefix|--base-url|--iconset-dir|--prefix|--rename-set)
            [[ $action == rewrite-json && $# -gt 1 ]] || die "选项仅用于 make rewrite-json：$1"
            REWRITE_CLI+=("$1" "$2")
            shift 2
            ;;
        --allow-static-ico)
            [[ $action == build ]] || die '--allow-static-ico 仅用于 make build'
            BUILD_OPTIONS+=(--allow-static-ico); shift
            ;;
        --dry-run|--apply|--rewrite-prefix)
            [[ $action == rewrite-json ]] || die "$1 仅用于 make rewrite-json"
            REWRITE_CLI+=("$1")
            shift
            ;;
        *) die "不支持的 Make 任务参数：$1" ;;
    esac
done
[[ -n $TARGET_OPTION ]] || die '缺少分发目录 TARGET'
TARGET_OPTION=$(abs_path "$TARGET_OPTION")
if [[ -n $CONFIG_OPTION ]]; then CONFIG_OPTION=$(abs_path "$CONFIG_OPTION"); fi

if [[ $action == rewrite-json ]]; then
    [[ ${BASH_VERSINFO[0]} -gt 4 || (${BASH_VERSINFO[0]} -eq 4 && ${BASH_VERSINFO[1]} -ge 1) ]] ||
        die 'rewrite-json 需要 Bash 4.1+（macOS 可安装 Homebrew Bash）'
    if [[ -z $CONFIG_OPTION ]]; then
        if [[ -f $PROJECT_DIR/scripts/config.sh && ! -L $PROJECT_DIR/scripts/config.sh ]]; then CONFIG_OPTION="$PROJECT_DIR/scripts/config.sh"; fi
    else
        CONFIG_OPTION=$(resolve_config "$CONFIG_OPTION" "$PWD")
    fi
    require_config "$CONFIG_OPTION"
    load_config "$CONFIG_OPTION"
    if [[ -n $SOURCE_OPTION ]]; then die 'rewrite-json 只改目标 JSON，不需要 SOURCE；请移除 SOURCE 参数'; fi
    # REWRITE_OLD_* 与 REWRITE_* 来自命令行环境（例如脚本调用）；不会把执行环境的高优先级 make 变量盲目带进配置。
    base=${REWRITE_BASE_URL:-$ICON_BASE_URL}
    args=(rewrite-json --python "$PYTHON" --target "$TARGET_OPTION" --base-url "$base")
    # 旧前缀来自现有 JSON，而非刚修改、尚未重建的 ICON_BASE_URL。
    if [[ -n ${REWRITE_OLD_BASE_URL+x} ]]; then args+=(--old-base-url "$REWRITE_OLD_BASE_URL"); fi
    if [[ -n ${REWRITE_OLD_ICONSET_DIR+x} ]]; then args+=(--old-iconset-dir "$REWRITE_OLD_ICONSET_DIR"); fi
    if [[ -n ${REWRITE_ICONSET_DIR+x} ]]; then args+=(--iconset-dir "$REWRITE_ICONSET_DIR"); fi
    if [[ -n ${ICONSET_DIR+x} && $ICONSET_DIR != . ]]; then
        if [[ -z ${REWRITE_OLD_ICONSET_DIR+x} ]]; then args+=(--old-iconset-dir "$ICONSET_DIR"); fi
        if [[ -z ${REWRITE_ICONSET_DIR+x} ]]; then args+=(--iconset-dir "$ICONSET_DIR"); fi
    fi
    if [[ -n ${REWRITE_OLD_PREFIX-} ]]; then die '无需 REWRITE_OLD_PREFIX；需改前缀请设 REWRITE_RENAME_PREFIX=1 和 REWRITE_PREFIX'; fi
    if [[ -n ${REWRITE_RENAME_SET-} ]]; then args+=(--rename-set "$REWRITE_RENAME_SET"); fi
    if [[ -n ${REWRITE_RENAME_PREFIX-} && ${REWRITE_RENAME_PREFIX-} -ne 0 ]]; then
        args+=(--rewrite-prefix --prefix "${REWRITE_PREFIX-}"); fi
    if [[ ${REWRITE_DRY_RUN-1} =~ ^(0|no|false)$ ]]; then args+=(--apply)
    else args+=(--dry-run); fi
    args+=("${REWRITE_CLI[@]}")
    exec bash "$PROJECT_DIR/scripts/rewrite-entry.sh" "${args[@]}"
fi

if [[ $action == verify ]]; then
    if [[ -n $SOURCE_OPTION ]]; then export VERIFY_SOURCE="$SOURCE_OPTION"; fi
    export VERIFY_PIXELS="${VERIFY_PIXELS:-0}"
    export PYTHONPATH="$SCRIPT_DIR/lib${PYTHONPATH:+:$PYTHONPATH}"
    if [[ -n $CONFIG_OPTION ]]; then CONFIG_OPTION=$(resolve_config "$CONFIG_OPTION" "$PWD"); fi
    if [[ -z $CONFIG_OPTION ]]; then
        if [[ -f $PROJECT_DIR/scripts/config.sh && ! -L $PROJECT_DIR/scripts/config.sh ]]; then CONFIG_OPTION="$PROJECT_DIR/scripts/config.sh"; fi
    fi
    load_config "$CONFIG_OPTION"
    selected_channels=()
    for ((channel_option_index = 0; channel_option_index < ${#VERIFY_OPTIONS[@]}; channel_option_index++)); do
        if [[ ${VERIFY_OPTIONS[channel_option_index]} == --channel ]]; then
            selected_channels+=("${VERIFY_OPTIONS[channel_option_index + 1]}")
        fi
    done
    if (( ${#selected_channels[@]} == 0 )) && [[ -n ${JSON_DIR+x} && $JSON_DIR != . ]] && (( ${#ICON_CHANNEL_BASE_URLS[@]} == 0 )); then selected_channels=("$JSON_DIR"); fi
    if (( ${#selected_channels[@]} > 0 )); then
        for requested_verify_channel in "${selected_channels[@]}"; do
            [[ $requested_verify_channel != *[[:cntrl:]]* ]] || die '渠道名不能包含换行或控制字符'
            known_verify_channel=0
            for named_verify_channel in ${ICON_CHANNEL_NAMED_BASES-}; do
                if [[ $named_verify_channel == "$requested_verify_channel" ]]; then known_verify_channel=1; break; fi
            done
            (( known_verify_channel == 1 )) || die "未配置渠道：$requested_verify_channel（请核对 web/ 下的实际目录名和配置大小写）"
        done
        ICON_VERIFY_CONFIG="$CONFIG_OPTION" ICON_VERIFY_PROJECT="$PROJECT_DIR" PYTHONPATH="$SCRIPT_DIR/lib${PYTHONPATH:+:$PYTHONPATH}" python3 - "$TARGET_OPTION" "${selected_channels[@]}" <<'PY'
import os, subprocess, sys
from pathlib import Path

project = Path(os.environ["ICON_VERIFY_PROJECT"])
config = Path(os.environ["ICON_VERIFY_CONFIG"])
result = 0
for channel in sys.argv[2:]:
    if not (project / "web" / channel).is_dir():
        print(f"配置中的 JSON 渠道目录不存在（已有渠道不能自动创建）：{project / 'web' / channel}", flush=True)
        result = 1
        continue
    print(f'校验渠道 {channel}：', flush=True)
    cmd = [
        os.environ.get("BASH", "bash"), str(project / "scripts/verify.sh"),
        "--config", str(config), "--target", sys.argv[1],
    ]
    env = {k: v for k, v in os.environ.items() if k not in {'ICON_BASE_URL', 'JSON_DIR'}}
    check = subprocess.run(cmd + ['--channel', channel], env=env)
    if check.returncode:
        result = check.returncode
raise SystemExit(result)
PY
            result=$?
            exit "$result"
    fi
    # 旧配置没有渠道表时走原来的单目标校验入口；有渠道名但尚未注册目录也直接校验图片目录。
    args=(--target "$TARGET_OPTION")
    if [[ -n $CONFIG_OPTION ]]; then args+=(--config "$CONFIG_OPTION"); fi
    exec "${BASH:-bash}" "$SCRIPT_DIR/verify.sh" "${args[@]}"
fi

if [[ $action == build ]]; then
    # 显式 SOURCE 允许自定义源树；没有指定时 build.sh 使用项目 icon。
    args=(--target "$TARGET_OPTION")
    if [[ -n $SOURCE_OPTION ]]; then args+=(--source "$SOURCE_OPTION"); fi
    if [[ -n $CONFIG_OPTION ]]; then args+=(--config "$CONFIG_OPTION"); fi
    args+=("${BUILD_OPTIONS[@]}")
    exec "${BASH:-bash}" "$SCRIPT_DIR/build.sh" "${args[@]}"
fi

# clean 只删除项目的分发输出目录；先拒绝源、根和项目路径，再检查目标符号链接。
# 不跟随符号链接；可能触及已有的自定义目标，先打印将删除的 TARGET。
if [[ -n $CONFIG_OPTION ]]; then CONFIG_OPTION=$(resolve_config "$CONFIG_OPTION" "$PWD"); fi
if [[ -z $CONFIG_OPTION ]]; then
    if [[ -f $PROJECT_DIR/scripts/config.sh && ! -L $PROJECT_DIR/scripts/config.sh ]]; then CONFIG_OPTION="$PROJECT_DIR/scripts/config.sh"
    else
        # 独立复制的最小外壳可没有脚本配置；默认安全目录仍是副本自己的 dist。
        CONFIG_OPTION=/dev/null
    fi
fi
require_config "$CONFIG_OPTION"
load_config "$CONFIG_OPTION"
validate_nonnegative_int WEBP_LOSSLESS "$WEBP_LOSSLESS" 0 1
# 不带 TARGET 的 clean 尊重配置的 DIST_DIR；显式 TARGET 优先。
if [[ -z $TARGET_OPTION ]]; then TARGET_OPTION=$(abs_path "$DIST_DIR"); fi
[[ $TARGET_OPTION != */ ]] || TARGET_OPTION=${TARGET_OPTION%/}
TARGET=$(ICON_CLEAN_TARGET="$TARGET_OPTION" ICON_CONTROL_SOURCE="$SOURCE_OPTION" \
    ICON_CONTROL_SOURCE_ROOT="${SOURCE:-}" ICON_PROJECT_DIR="$PROJECT_DIR" python3 - <<'PY'
import os, sys
from pathlib import Path
project = Path(os.environ['ICON_PROJECT_DIR']).resolve()
raw = os.environ['ICON_CLEAN_TARGET']
if not raw or Path(raw).name in ('', '.', '..') or raw in ('/', '//'):
    sys.exit('无效的分发目录')
# 拒绝包含符号链接的清理路径（包括父目录）；不存在的新建子目录允许按真实父级确认。
existing = raw
while not os.path.lexists(existing):
    existing = os.path.dirname(existing)
    if existing == str(Path(existing).parent):
        break
if os.path.islink(existing) or not os.path.isdir(existing):
    sys.exit(f'分发路径已存在的父级必须为真实目录：{existing}')
target = Path(raw).resolve()
# 不对含软链接的父路径作递归删除；也拒绝同一个输出目录本身是软链接。
if os.path.lexists(raw) and (os.path.islink(raw) or not os.path.isdir(raw)):
    sys.exit(f'TARGET 必须是独立的真实目录：{raw}')
sources = [project / 'icon', project / 'scripts', project]
for item in ('ICON_CONTROL_SOURCE', 'ICON_CONTROL_SOURCE_ROOT'):
    if os.environ.get(item):
        sources.append(Path(os.environ[item]).resolve())
for src in sources:
    if target == src or target in src.parents:
        sys.exit(f'拒绝清理：TARGET 是源目录本身或其上级：{target}')
if target == project or target == project.parent or target == Path(target.anchor):
    sys.exit(f'拒绝清理项目根或文件系统根：{target}')
if project not in target.parents:
    sys.exit(f'仅清理项目的分发目录：{target}')
# 只允许清理项目里的实目录；不能删除项目以外或整个项目。
# 允许显式指定项目内独立输出目录；项目根、源目录及其祖先已排除，不删除其它文件。
print(target)
PY
) || die '清理目标不安全；未删除文件'
# 要删除最终目录的完整解析路径已在 Python 中核对，此处仅处理实目录。
printf '清除分发目录：%s（icon 和其他文件不删除）\n' "$TARGET"
rm -rf -- "$TARGET"
