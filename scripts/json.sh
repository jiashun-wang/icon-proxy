#!/usr/bin/env bash
# 由 build.sh 在独立子 shell 调用：每个 dist 图标集目录生成同名 JSON。
# 仅写暂存目录，已发布的 dist 在验证之前保持原样。
set -Eeuo pipefail
if [[ -z ${DEST-} ]]; then DEST=$STAGE; fi

manifest_filename() {
    # POSIX 目录本身可以含换行，Bash 不会把它放进控制输出；将原始目录名作为单个子进程参数传递避免环境文本编码分歧。
    local prefix_name=$1 folder=$2
    local print_manifest_name='
import sys
label = sys.argv[1]
if not label or label in {".", ".."} or any(ord(c) < 32 for c in label):
    raise SystemExit(1)
safe = "abcdefghijklmnopqrstuvwxyz0123456789-_"
print("".join(c if c in safe else "_" + c.encode("utf-8").hex().upper() for c in label) + ".json")'
    python3 -c "$print_manifest_name" "$prefix_name${folder##*/}"
}

json_escape() {
    local value=$1 result='' char i code
    for ((i=0; i<${#value}; i++)); do
        char=${value:i:1}
        case $char in
            '"') result+='\"' ;;
            '\') result+='\\' ;;
            $'\b') result+='\b' ;;
            $'\f') result+='\f' ;;
            $'\n') result+='\n' ;;
            $'\r') result+='\r' ;;
            $'\t') result+='\t' ;;
            *)
                printf -v code '%d' "'$char"
                if (( code < 32 )); then
                    printf -v char '\\u%04x' "$code"
                fi
                result+=$char
                ;;
        esac
    done
    printf '%s' "$result"
}

write_json() {
    local folder=$1
    local -a images=()
    local relative leaf url first=1 name prefix
    mapfile -d '' -t images < <(cd -P -- "$STAGE" && find "./$folder" -type f -name '*.webp' -print0 | sort -z)
    if (( ${#images[@]} == 0 )); then die "无法生成空清单：$folder"; fi
    name=${folder##*/}
    # 中文目录取末级路径片段，不拼出整个目录树；可通过 PATH_SEGMENT_PREFIX 自定义。
    name="$PATH_SEGMENT_PREFIX$name"
    name=$(json_escape "$name")
    prefix=${ICON_BASE_URL%/}
    if [[ ${ICONSET_DIR-.} != . ]]; then prefix="$prefix/$ICONSET_DIR"; fi
    printf '{\n  "name": "%s",\n  "icons": [' "$name"
    for relative in "${images[@]}"; do
        relative=${relative#./}
        leaf=${relative##*/}
        # 末级文件名原样作为 name；URL 的路径段按 RFC 3986 编码。
        url=$(public_url "$prefix" "${relative%/*}" "$leaf") || die "无法生成 URL：$relative"
        if (( first )); then first=0; printf '\n'; else printf ',\n'; fi
        # JSON 语法本身需要转义引号；反斜杠和秒号分别按 JSON 规则转义。
        printf '    {"name":"%s","url":"%s"}' "$(json_escape "$leaf")" "$(json_escape "$url")"
    done
    printf '\n  ]\n}\n'
}

build_manifests() {
    local folder entry relative
    local -a folders=() images=()
    local -A names_used=()
    MANIFEST_COUNT=0
    [[ -d $DEST && ! -L $DEST ]] || die "图标集构建目录不存在：$DEST"
    # 按图标集文件夹生成主清单；允许图标集目录内包含更深目录。
    mapfile -d '' -t folders < <(cd -P -- "$DEST" && find . -mindepth 1 -maxdepth 1 -type d ! -name '.*' -print0 | sort -z)
    if [[ -f $DEST/root.webp || -L $DEST/root.webp ]]; then folders+=('./.'); fi
    for entry in "${folders[@]}"; do
        folder=${entry#./}
        # 一个图标集包含其下的所有子目录：递归列出，不以每个子目录各造一份 JSON。
        mapfile -d '' -t images < <(cd -P -- "$DEST" && find "./$folder" -type f -name '*.webp' -print0 | sort -z)
        (( ${#images[@]} > 0 )) || continue
        # 清单文件名与 dist 下发布目录同名，只编码末级目录名；不把子目录混成多个主清单。
        if [[ -n $PATH_SEGMENT_PREFIX || $folder == . ]]; then
            relative=$(manifest_filename "$PATH_SEGMENT_PREFIX" "$folder") || die "无法生成 JSON 文件名：$folder"
        else
            relative=$(manifest_filename '' "$folder") || die "无法生成 JSON 文件名：$folder"
        fi
        [[ -z ${names_used[${relative,,}]-} ]] || die "目录映射到相同 JSON 文件名（忽略大小写）：${names_used[${relative,,}]} / $folder"
        names_used[${relative,,}]=$folder
        if ! write_json "$folder" >"$DEST/$relative"; then die "写入清单失败：$relative"; fi
        printf '  %s（%d 个图标）\n' "$relative" "${#images[@]}"
        MANIFEST_COUNT=$((MANIFEST_COUNT + 1))
    done
    [[ $MANIFEST_COUNT -gt 0 ]] || die '没有找到可生成 JSON 的图标集目录'
}
