# Icon Proxy · WebP 可分发图标集

上游 `icon/` 保持原样。脚本读取其中的图标，在隔离的暂存目录生成与上游同名的 `dist/` 图标集目录，以及单独的渠道 JSON 清单；校验通过后，图片换入 `dist/`、清单换入对应渠道目录。默认只生成 `web/github/` 的 22 份 JSON；仅在显式指定 `CHANNEL=Cloudflare`、`CHANNEL=jsDelivr` 等参数时追加对应渠道。各渠道共用 `dist/` 的图片。源文件、扩展名之外的图片名称、图标集的相对路径均保留；已是 WebP 的图片逐字节复用。

## 一条命令全量构建

在 macOS 或 Linux 上，进入项目根目录，运行一键构建：

```sh
make
```

[Makefile](/Users/wjs/Desktop/个人技术开发项目/icon-proxy/Makefile) 会调用现有脚本依次完成转换、生成清单、校验，并在成功后更新 `dist/`。同一套命令也覆盖后续维护：

```sh
make verify                       # 只读检查已有分发文件、清单和 URL
make verify VERIFY_PIXELS=1       # 额外逐张对照 `icon` 的原图检查像素
make verify CONFIG=my-release.sh  # 校验另一套配置，TARGET 可指定输出目录
make rewrite-json                 # 按配置批量改 JSON 中的 baseURL 和图标集路径（先预览）
make test                         # 在隔离临时项目运行测试，不动 icon/dist
make help                         # 目标与变量速查
make clean                        # 可选：删除本项目的分发目录（默认 dist）
```

### 批量修改 JSON 的 baseURL 和目录

改 [scripts/config.sh](/Users/wjs/Desktop/个人技术开发项目/icon-proxy/scripts/config.sh) 里的 `ICON_BASE_URL`，**不重编码 WebP**。渠道目录启用后，离线改写请用一份 JSON 目录的副本，并通过 `TARGET` 明确指向副本（不在 `icon` 或 `dist` 内），例如旧式自包含分发副本；以下命令仅用于这种目录。若要在已迁到渠道的清单上改 URL，先复制清单目录到独立位置，再指向该副本。

```sh
make rewrite-json TARGET="$PWD/other/old-publish"                         # 预览
make rewrite-json TARGET="$PWD/other/old-publish" REWRITE_DRY_RUN=0       # 写入该副本
```

在自包含旧清单副本中从现有 JSON 及其图片位置推导旧 URL 根；**不会将已改成新发布地址的 `ICON_BASE_URL` 当作旧地址比较**。旧清单即使仍用编码或带前缀的名称，也能按实际图片目录定位后迁移；迁移后使用文件夹原名对应的 JSON 文件名，磁盘图片不动。标准配置无需 `ICONSET_DIR`，一次迁移后，再次预览应显示无需修改。

- 只改目标 URL：用 `REWRITE_BASE_URL` 临时覆盖配置；目标路径可含公共目录，用 `REWRITE_ICONSET_DIR="CDN/Pack"`，不再套用旧配置的目录作 URL 路径。`REWRITE_ICONSET_DIR="."` 表示无额外 URL 目录。
- 改清单名称前缀：增加 `REWRITE_RENAME_PREFIX=1 REWRITE_PREFIX=新前缀`；也可把 `REWRITE_PREFIX` 设为空来去掉前缀。需要自定义新目录尾名时用 `REWRITE_RENAME_SET=名称`，会更新简单 `name` 与对应清单文件名。
- 自动推导仅接受有明确对应关系的清单。复杂自定义布局、不同旧 URL 根，或使用显式旧 `REWRITE_RENAME_SET` 等的旧编码名称时，请显式给出旧地址和旧普通布局中的 URL 目录：

```sh
make rewrite-json TARGET="$PWD/other/old-publish" \
  REWRITE_OLD_BASE_URL="https://old.example.com" REWRITE_OLD_ICONSET_DIR="IconSet/Color" \
  REWRITE_BASE_URL="https://new.example.com" REWRITE_ICONSET_DIR="CDN/Pack"
```

`REWRITE_OLD_BASE_URL` 省略时由现有 JSON 推导。提供旧 URL 但省略 `REWRITE_OLD_ICONSET_DIR` 时，路径前的公共目录直接写在旧 URL 中（等效 `.`）。`REWRITE_OLD_*` 只用于核对旧清单 URL，不会把旧值写回配置。`make rewrite-json` 不改 `icon/`、不改图片、不运行转换器。**改完 URL 后不要直接再次运行 `make`**，它会重建分发图及清单；用新配置运行 `make verify` 检查。

默认图片目录 `dist/` **不含 JSON**，且只发布 `web/github/`。运行 `make CHANNEL=Cloudflare` 或 `make CHANNEL=jsDelivr` 才为该次构建增加对应渠道清单；用 `make CHANNEL=Cloudflare,jsDelivr` 可一次选择多个。未指定 `CHANNEL` 时不会刷新或删除已有的可选渠道清单。全部选择的渠道共用图片和转换缓存，但按各自的图片根 URL 独立生成、校验；不改不相关渠道。`ICON_CHANNEL_<渠道>_BASE_URL` 登记可选图片前缀，`JSON_DIR` 指定默认渠道目录（`github`）。不设置 `JSON_DIR` 及渠道变量的旧配置仍可生成自包含清单，适合独立分发。

每次构建只将校验通过的 WebP 纳入候选产物；已确认输出和源指纹保留在项目的 `.icon-proxy-build/`，不要手工修改。正常重跑也校验源指纹和逐张输出校验码，只转换未完成项；修改源图后拒绝混用旧缓存，也不能以一次成功构建的同目录缓存代替后续另一组源图。转换耗时与图片数量不同，不能单凭终端停一行判断卡死；确认旧构建已退出后再运行，避免同时运行两个转换进程。失败项不会阻断其他图片的转换，处理后清理报告再复用同一命令。

`make RENDER_TIMEOUT=15 FAILURE_REPORT=render-failures.tsv` 可设置每张 SVG 渲染 / 栅格解码及后续编码的子进程期限（默认 30 秒，范围 1..3600；渲染与编码各自受此期限约束）。`RENDER_ATTEMPTS` 和 `--skip-existing` 仅兼容旧调用；新流程每轮会跳过失败项并继续，固定单次尝试，不自动循环重踩同一张。超时终止本项进程；失败和成功项的状态在日志、工作目录中分别保存。成功的重试会删除已解决的显式报告，旧报告占据同路径时不会未经确认覆盖。若仍有失败，保留旧 `dist` 并返回非零。默认报告在调用目录的 `icon-proxy-failures.tsv`；自定义 `FAILURE_REPORT` 使用相对于调用目录的路径或绝对路径，需为新路径或清理已处理的同路径报告。

未开启 `ALLOW_ICO=1` 时，保留对多尺寸 ICO 的拒绝，并把该项写进失败列表，其他图仍转换；如果确实接受仅保留 ICO 最大尺寸的一张静态 WebP，可在自己配置里设 `ALLOW_ICO=1` 或 `make BUILD_ARGS="--allow-static-ico"`。源中不同格式撞同名目标时，保留每张源图的独立 WebP：第一个保留原名，后续用 `.variant-2.webp` 等名称，并写入 JSON；不会用后处理的文件覆盖前一个。路径里中文的 URL 编码、嵌套集归入同一顶层 JSON 与原来一致。`make verify VERIFY_PIXELS=1` 可逐张校验最终发布内容。

`SOURCE`、`TARGET` 和 `CONFIG` 分别可覆盖源图目录（默认 `icon`）、分发目录和配置文件。**使用自定义 `CONFIG` 时，构建、验收和清理都要指定同一配置**，否则 URL 或目录可能不一致。`make` 不负责修改或上传仓库，也不会修改 `ICON_BASE_URL`；仍按下一节修改配置。`make clean` 只删除实目录，拒绝 `icon`、`scripts`、项目根及其上级；如需保留 `dist` 中的额外分发文件，先确认输出目录用途再用此目标。`make test` 在临时项目里转换合成图片并验证公开类型、映射与损坏文件检查，不接触真实 `icon` 或 `dist`。完整转换回归可运行 `bash scripts/tests/regression.sh`；需要 Bash 4.3+，macOS 可用 Homebrew 安装该版本。

也可直接调用同一套底层脚本：

```sh
bash scripts/build.sh
```

默认会生成 `dist/<图标集>/<原相对路径>.webp`，JSON 位于 `web/github/<图标集>.json`，**不在 `dist/` 内**。图片 URL 仍以 `ICON_BASE_URL` 指向的图片目录为根；更改 JSON 存放渠道不改变图片路径。每个 JSON 使用 [QureColor-All.json](https://raw.githubusercontent.com/Koolson/Qure/refs/heads/master/Other/QureColor-All.json) 的 `name` / `icons` 字段和 `name` / `url` 条目结构：

```json
{
  "name": "Color",
  "icons": [
    {"name": "Star_1.webp", "url": "https://raw.githubusercontent.com/Koolson/Qure/master/IconSet/Color/Star_1.webp"}
  ]
}
```

`name` 保留磁盘上的原文件名，只把扩展名改为 `.webp`；`url` 保留表示相对路径和子目录的 `/`，对其余路径段中的中文、空格及 `#`、`?`、`%` 等字符做 UTF-8 百分号编码，与 HTTP 客户端的字面路径一致。含空格和非 ASCII 字符的图标集通过可移植的 ASCII JSON 文件名保存清单，完整原名在 JSON 的 `name` 字段及 URL 解码后的路径中。目录名不合并成一段。清单文件名前缀默认为空（`<图标集目录名>.json`）；可在配置中用 `PATH_SEGMENT_PREFIX` 区分多份清单（例如 `Color-<目录名>.json`）。每个顶层图标集目录生成一份清单，其下嵌套文件保留在 URL 中。例如对 `通用泛用/时间logo/day_01_96px.webp`，`url` 的目录部分是 `通用泛用/时间logo/` 的相应 URL 编码，而不是把整个相对目录当作单个文件名编码。

### 单独生成 123pan 清单

`123pan` 的图片地址来自上传后的分享链接，不能用公共图片根拼接，也不参与上面的 `make CHANNEL=...` 渠道构建。把导出的工作簿放在项目的 [data/202612280416583381202.xlsx](</Users/wjs/Desktop/个人技术开发项目/icon-proxy/data/202612280416583381202.xlsx>)（这是 123pan 的输入位置，不是图标源目录 `icon/`），然后运行：

```sh
python3 scripts/build-123pan.py --dry-run  # 只预览图标集和条目数量
python3 scripts/build-123pan.py --check-dist  # 对照 dist 与工作簿，列出缺失的 WebP
python3 scripts/build-123pan.py --check-dist dist --workbook data/202612280416583381202.xlsx
python3 scripts/build-123pan.py            # 生成到 web/123pan/
python3 scripts/tests/test_build_123pan.py  # 离线合成工作簿测试
```

`--check-dist [DIR]` 只读核对 `DIR` 下每个顶层图标集目录的 `.webp` 是否在选定工作簿的 `文件夹` 列中有完整位置；可传别的 `DIR`，默认项目的 `dist/`。有缺失时列出分类和文件名，退出码为 `1`，无缺失为 `0`。不按分享链接或数值大小判断是否已上传；检测不到该目录或工作簿错误时也会报错退出。检查不会改写清单、生成图片或上传，`dist` 的嵌套子目录不另生成清单。

脚本只使用 Python 标准库，从活动工作表按 `源名称`、`文件夹`、`文件大小`、`文件链接` 四列读取记录。按 `文件夹` 里的 `/图标集/…/文件名.webp` 顶层图标集分组，保留每条原始文件链接，生成与 GitHub 相同的 `name` / `icons[name,url]` 结构；不翻译、编码或猜测分享地址，也不改写 `url` 为某个公共前缀。工作簿未列出的图标和分类不生成，空行忽略。JSON 按图标名排序并使用 UTF-8 文本；图片只链接原工作簿中的地址，不上传、不复制或转换。脚本只替换它生成的同名清单，其他分类及手工文件保持原样；`--sheet 工作表名` 可指定表，`--target DIR` 可指定既有目录，`--source icon` 可额外检查工作簿内各文件是否与该源目录下的 WebP 同名。格式、重复或冲突条目有误时不会替换现有清单。

## 修改配置

通常只需要编辑 [scripts/config.sh](scripts/config.sh)：

```sh
# 图片在仓库 dist/ 下；每个渠道的 JSON 单独放在 web/<渠道>/。
DIST_DIR="dist"
JSON_DIR="github"

# 各渠道的图片 URL 根，JSON 放在渠道根目录的 <图标集>.json，图片共用 dist。
ICON_CHANNEL_github_BASE_URL="https://raw.githubusercontent.com/jiashun-wang/icon-proxy/main/dist"
ICON_CHANNEL_Cloudflare_BASE_URL="https://figures.de5.net"
ICON_CHANNEL_jsDelivr_BASE_URL="https://cdn.jsdelivr.net/gh/jiashun-wang/icon-proxy@main/dist"

# 默认图片根，兼容自带单目录清单、且不登记渠道映射的旧配置。
ICON_BASE_URL="https://raw.githubusercontent.com/jiashun-wang/icon-proxy/main/dist"

# 可选 JSON 的 name 前缀；不改磁盘上的文件夹或 JSON 文件名。
PATH_SEGMENT_PREFIX=""
```

`ICON_CHANNEL_<渠道>_BASE_URL` 的 `<渠道>` 是 `web/` 下已存在的实目录原名（例如 `Cloudflare`、`jsDelivr`）；可登记多个图片前缀，但它们只提供映射，**不自动发布**。用 `make build CHANNEL=Cloudflare`（亦可只写 `make CHANNEL=Cloudflare`）增加 Cloudflare 渠道，用 `make CHANNEL=jsDelivr` 选择 jsDelivr；逗号分隔可同时选择多个，重复选择同一渠道只生成一次。也支持 `make verify CHANNEL=Cloudflare` 或 `make verify CHANNEL=Cloudflare,jsDelivr`。渠道名区分大小写；未登记或拼写错误的选项会报错，不猜测或创建 `web/` 渠道实目录。

Cloudflare 根 URL 是 `https://figures.de5.net`，所以根目录图片为 `<根>/<原文件名>.webp`，嵌套图片仍为 `<根>/<图标集>/<子目录>/<原文件名>.webp`，**URL 中没有 `dist/`**；不采用带 `dist/` 的仓库 raw 链接布局。生成文件仍是 `web/Cloudflare/<图标集>.json`，图片仍是仓库 `dist/` 下的同一批 WebP。jsDelivr 使用 GitHub 仓库直连地址 `https://cdn.jsdelivr.net/gh/jiashun-wang/icon-proxy@main/dist`，生成 `web/jsDelivr/<图标集>.json`；其中 `@main` 是分支引用，图片更新后是否立即返回新版仍取决于 jsDelivr 缓存。各渠道分别校验自己的图片前缀，网址不得带查询片段或凭据；例如将 jsDelivr 的图片前缀写错，会使本轮构建因该渠道校验失败而不发布。`JSON_DIR` 必须是 `web/` 下直接子目录名且与 `dist` 分隔，须指向已配置的渠道以按它构建；未提供渠道变量时仍按 `ICON_BASE_URL` 处理独立旧配置。常规渠道的 URL 规则是：`<该渠道图片根>/<图标集文件夹>/<文件夹内相对路径>/<原文件名>.webp`；`icon/` 根目录的图片为 `<该渠道图片根>/<原文件名>.webp`。JSON 所在位置不属于图片 URL 路径，前缀不额外解码或规范化。

需要保留多套分发配置时，复制配置，只写不同的字段，然后通过 `--config` 传入；不必修改默认配置：

```sh
# my-release.sh
ICON_BASE_URL="https://cdn.example.com/icons"
PATH_SEGMENT_PREFIX="Color-"
DIST_DIR="releases/color"
ALLOW_ICO=1
```

```sh
bash scripts/build.sh --config my-release.sh
bash scripts/verify.sh --config my-release.sh
```

上例没有设置 `JSON_DIR` 或渠道 URL 表，是 `releases/color/` 内的自包含分发，不会更新项目的 GitHub 等其他渠道清单。`--target DIR` 始终指向图片目录；`--source DIR` 可指定另一份同结构的源数据。默认 `make verify` 只校验 GitHub 及其共享图片目录；加 `CHANNEL=Cloudflare` 或 `CHANNEL=jsDelivr` 才额外校验相应清单。直接使用 `bash scripts/verify.sh --target DIR --channel Cloudflare` 指向该渠道；也可用 `JSON_DIR`、`ICON_BASE_URL` 指定要核对的渠道与图片根。自定义配置按 shell 语法加载，应由自己维护；JSON 的 `name` 和 URL 来自配置及实际产物，不保留参考文件里 Qure 的名称或 URL 前缀。

## 格式与画质

- PNG、JPEG、GIF 等栅格输入用 ImageMagick 解码为 PNG，SVG 用 `rsvg-convert` 做矢量渲染后，再由 `cwebp` 编码为 WebP。SVG 保持比例和内嵌图片。默认 `WEBP_SVG_MIN_SIZE=512`：最长边小于 512px 的小画布会先放大矢量画布，避免 `1em` 等微型画布变成约 12px 的图标；原生尺寸已达标的 SVG 不额外放大。将此值设为 `0` 恢复 SVG 极简模式（仅按原生尺寸转换），也可设为更大的值，非 SVG 不受此设置影响。透明通道及内嵌 SVG 图片保留，不裁切、不转换为 GIF。
- 已是 **WebP** 的图片直接复制原始字节，不再次有损压缩。非 WebP 默认有损质量 `WEBP_QUALITY=90`、压缩方法 `WEBP_METHOD=6`、透明度质量 100；改为 `WEBP_LOSSLESS=1` 可以无损编码非 WebP 源（不是把 JPEG 或 SVG 变回无损源）。`WEBP_MAX_SIDE` 默认 `0` 不限尺寸；设为正整数时才等比缩小超过该边的栅格图和非栅格化 SVG。两者同时设置时 SVG 先提升到 `WEBP_SVG_MIN_SIZE` 的目标，再受 `WEBP_MAX_SIDE` 上限约束。
- `ALLOW_ICO=0` 默认拒绝多尺寸 ICO，防止仅发布一个尺寸后令其它像素尺寸的视觉内容丢失。本项目的上游 ICO 为单层 16×16，构建时可显式使用 `ALLOW_ICO=1`；对多层 ICO 转换结果仅为**最大面积、最高色深的一层**的静态 WebP。这不是多帧 ICO 的等价替代；GIF 等动画发布的是首帧静态图标。需要动态图片时，应交给单独的流程。
- 上游的 `.DS_Store` 等隐式辅助文件不会输出。有不支持的、无扩展名的或具名非图片文件时，构建失败，不做静默跳过。改变的扩展名不改变原名称，匹配保留扩展名之外的部分；同集若同时存在 `foo.png` 和 `foo.svg`，两者目标相同，会被拒绝，而不是任选其一。

## 可维护性与失败处理

| 入口                                  | 作用                                                                                                    |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| [scripts/build.sh](scripts/build.sh)   | 全量暂存构建：先转换，再生成清单，再校验，最后换入目标；`--source`、`--target` 可指定临时验证目录。 |
| [scripts/cwebp.sh](scripts/cwebp.sh)   | 按实际扩展名选择格式转换，已是 WebP 时字节复用。                                                        |
| [scripts/json.sh](scripts/json.sh)     | 从产物目录生成清单，不维护容易失效的手写图标列表。                                                      |
| [scripts/verify.sh](scripts/verify.sh) | 只读检查现有 `dist`，不需要重做转换。                                                                 |
| [scripts/config.sh](scripts/config.sh) | 唯一的默认配置入口；共享规则在 [scripts/lib/common.sh](scripts/lib/common.sh)。                          |

每次为全量暂存，不向旧 `dist` 增量混入历史图片或 JSON；校验或转换失败时旧 `dist` 保留，临时文件清理不涉及 `icon/`。成功的发布目录不保留源格式、脚本、缓存或手写附加文件；若要加入自定义分发文件，请使用独立的分发配置/目录或后续发布步骤。暂存目录与被替换的旧版本都在同一目标父目录，最后在文件系统内换入；**替换切换不是读者/Web 服务器的锁或事务，不应直接在正在被访问的发布根上、无协调地更新**。CI 和静态托管建议生成到独立目录，再通过平台部署项目录；同时避免两个流程写同一个目标。

默认校验 RIFF 大小、WebP 结构及 JSON/URL 一致性。需要额外做像素回归时：

```sh
VERIFY_SOURCE=icon VERIFY_PIXELS=1 bash scripts/verify.sh
```

这会逐张解析/解码，比较 PNG/JPEG/WebP 栅格图的透明通道及预乘 RGB，在默认模式下核对原尺寸；无损 WebP 模式下颜色及 alpha 的容差严格收紧，有损模式下 PNG/JPEG 的 RGB 允许更高编码误差，透明通道仍不随 RGB 容差放宽。SVG 另走无损对照核对渲染尺寸和像素，因此受 librsvg/ImageMagick 版本和本地字体影响；可设 `VERIFY_ALLOW_SVG_DIFF=1` 跳过此渲染对照。ICO 多尺寸等不代表单张栅格图的情况不在逐像素比较范围内，仍校验格式与可解码性。验证源图可用 `VERIFY_SOURCE=DIR` 指向原始数据；单独做文件/URL 检查时不需指定源图，但在没有项目 `icon/` 的独立发布目录上不可做像素回归，请提供原图目录。`--skip-existing` 是显式兼容性选项，当前行为与默认相同。

在项目根目录运行合成数据的完整回归（不会转换或改动真实上游）：

```sh
bash scripts/tests/regression.sh
python3 scripts/tests/validate_artifacts.py "$PWD"
```

## 构建依赖

Linux：Bash 4.3+、findutils、Python 3.9+、[WebP](https://developers.google.com/speed/webp/download) CLI（`cwebp`、`dwebp`、`webpinfo`）、[ImageMagick](https://imagemagick.org/script/download.php) 和 [librsvg](https://gitlab.gnome.org/GNOME/librsvg) 的 `rsvg-convert`。macOS 的 Bash 3.2 不支持这些脚本，可从 Homebrew 安装较新的 Bash，并在该 bash 下运行。所需命令应在 `PATH`。目录替换由 Python 对同父目录的两个目录名调用系统重命名完成，不依赖 GNU 扩展选项。

例如 Debian/Ubuntu：

```sh
sudo apt install bash coreutils findutils python3 curl webp imagemagick librsvg2-bin
```

例如 macOS（Homebrew）：

```sh
brew install bash coreutils findutils python3 curl webp imagemagick librsvg
```

建议将这些工具版本与应用一起记录/固定；SVG 光栅化结果受渲染库、字体和版本影响。本流程只生成文件，不联网上传或修改仓库远端；将 `dist` 放到各渠道图片根 URL 对应的静态站点后，该渠道的清单 URL 才可访问。
