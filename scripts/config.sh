#!/usr/bin/env bash
# 唯一需要编辑的构建配置。需要修改映射时，复制本文件后用 --config 指定。
# 配置按 shell 语法加载，仅由同一用户维护；不要从不可信内容生成此文件。

# 图标集在远端仓库内的目录，也是 dist 下的目录名（根目录可写 "."）。
ICONSET_DIR="IconSet/Color"

# 图片的 URL 前缀，不含图标集目录及文件名；末尾无需写斜杠。
# 例如：https://raw.githubusercontent.com/Koolson/Qure/master
# 也可以用 https://example.com/assets 、相对 URL（如 assets）或 /icons。
ICON_BASE_URL="https://raw.githubusercontent.com/Koolson/Qure/master"

# 如有额外路径前缀，填任意非空文字作为 JSON 的 name；留空则用 ICONSET_DIR 的末级名称。
# 例如 PATH_SEGMENT_PREFIX=icon- 生成 icon-<图标集目录名>.json。
PATH_SEGMENT_PREFIX=""

# 默认 --target 在 dist/；可换成其他独立输出目录。
DIST_DIR="dist"

# 有损 WebP 默认设置。要无损转码可改为 1；不会放大原图片。
WEBP_LOSSLESS=0
WEBP_QUALITY=90
WEBP_METHOD=6
# 0 表示保留原始分辨率；仅设置正数时缩小超过上限的一边，保留比例及透明通道。
WEBP_MAX_SIDE=0

# ICO 只有一张图或保留其中的最大一帧。1 表示明确允许该降级；默认拒绝多尺寸 ICO，
# 避免将它误当成可一直切换尺寸的图标。检测到 ICO 时会提示此选项。
ALLOW_ICO=0
