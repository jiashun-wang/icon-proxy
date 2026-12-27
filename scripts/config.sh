#!/usr/bin/env bash
# 唯一需要编辑的构建配置。需要修改映射时，复制本文件后用 --config 指定。
# 配置按 shell 语法加载，仅由同一用户维护；不要从不可信内容生成此文件。

# 图标集输出目录由 data/ 的顶层文件夹自动推导，每个文件夹生成原名的 .json；
# 放在 data/ 根目录的图片进入 dist.json。ICONSET_DIR 已废弃，不再需要设置。

# 图片的 URL 前缀，不含图标集目录及文件名；末尾无需写斜杠。
# 例如：https://raw.githubusercontent.com/Koolson/Qure/master
# 也可以用 https://example.com/assets 、相对 URL（如 assets）或 /icons。
ICON_BASE_URL="https://raw.githubusercontent.com/jiashun-wang/icon-proxy/main/dist"

# 如有额外路径前缀，填任意非空文字作为 JSON 的 name；留空则保留图标集目录原名。
# 例如 PATH_SEGMENT_PREFIX=icon- 生成 icon-<图标集目录名>.json。
PATH_SEGMENT_PREFIX=""

# 图片位于 dist/；各渠道的 JSON 独立发布在 web/<渠道>/，按图标集文件夹原名生成。
# （渠道名 => 该渠道 JSON 内图片 URL 的前缀，不含图标集或文件名。）
# 图片地址已确认的渠道默认同时生成。新增渠道时在这里登记；123pan 尚未确认链接规则。
# 渠道小写，变量名为 ICON_CHANNEL_<通道>_BASE_URL；每项对应已有 web/<通道>/。
ICON_CHANNEL_github_BASE_URL="https://raw.githubusercontent.com/jiashun-wang/icon-proxy/main/dist"
ICON_CHANNEL_cstcloud_BASE_URL="https://gitservice.cstcloud.cn/jiashun-wang/icon-proxy/raw/branch/main/dist"
ICON_CHANNEL_gitcode_BASE_URL="https://raw.gitcode.com/jiashun-wang/icon-proxy/raw/main/dist"
JSON_DIR="github"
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
