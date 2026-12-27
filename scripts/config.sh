#!/usr/bin/env bash
# 唯一需要编辑的构建配置。需要修改映射时，复制本文件后用 --config 指定。
# 配置按 shell 语法加载，仅由同一用户维护；不要从不可信内容生成此文件。

# 图标集输出目录由 icon/ 的顶层文件夹自动推导，每个文件夹生成原名的 .json；
# 放在 icon/ 根目录的图片进入 dist.json。ICONSET_DIR 已废弃，不再需要设置。

# 图片的 URL 前缀，不含图标集目录及文件名；末尾无需写斜杠。
# 例如：https://raw.githubusercontent.com/Koolson/Qure/master
# 也可以用 https://example.com/assets 、相对 URL（如 assets）或 /icons。
ICON_BASE_URL="https://raw.githubusercontent.com/jiashun-wang/icon-proxy/main/dist"

# 如有额外路径前缀，填任意非空文字作为 JSON 的 name；留空则保留图标集目录原名。
# 例如 PATH_SEGMENT_PREFIX=icon- 生成 icon-<图标集目录名>.json。
PATH_SEGMENT_PREFIX=""

# 默认只在 web/github/ 生成 JSON。可选渠道通过 make CHANNEL=... 显式指定。
# JSON 都在各渠道根目录，按图标集文件夹原名命名；图片共用 dist/。
# 下面只记录链接映射、不改变发布布局。Cloudflare 前缀为 https://figures.de5.net。
ICON_CHANNEL_github_BASE_URL="https://raw.githubusercontent.com/jiashun-wang/icon-proxy/main/dist"
ICON_CHANNEL_Cloudflare_BASE_URL="https://figures.de5.net"
# jsDelivr 的 npm 镜像需要固定版本；这里按 GitHub 仓库路径引用 main 分支。
ICON_CHANNEL_jsDelivr_BASE_URL="https://cdn.jsdelivr.net/gh/jiashun-wang/icon-proxy@main/dist"
JSON_DIR="github"
DIST_DIR="dist"

# SVG 矢量渲染目标：过小的原生画布放大到至少此尺寸（最长边 ≥ 此值），已有 WEBP_MAX_SIDE 时以它为输出上限。
# 0 恢复各 SVG 的原尺寸。单独的 SVG 份数、大小阈值不由这里控制。
SVG_MIN_SIZE=512

# 有损 WebP 默认设置。要无损转码可改为 1；栅格原图不放大，SVG 遵循上面的矢量化尺寸。
WEBP_LOSSLESS=0
WEBP_QUALITY=90
WEBP_METHOD=6
# 0 表示保留原始分辨率；仅设置正数时缩小超过上限的一边，保留比例及透明通道。
WEBP_MAX_SIDE=0

# ICO 只有一张图或保留其中的最大一帧。1 表示明确允许该降级；默认拒绝多尺寸 ICO，
# 避免将它误当成可一直切换尺寸的图标。检测到 ICO 时会提示此选项。
ALLOW_ICO=0
