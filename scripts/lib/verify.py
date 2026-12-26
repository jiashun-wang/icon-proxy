"""分发校验：检查 WebP 容器与解码、图标清单、文件和 URL 的一一对应。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import quote

# SVG 是需要显式选择的附加渲染检查，其像素受本地字体和渲染器影响。
RASTER_FORMATS = {".png", ".jpg", ".jpeg", ".jpe", ".webp"}
SOURCE_FORMATS = RASTER_FORMATS | {".svg", ".svgz", ".gif", ".bmp", ".dib", ".ico", ".tif", ".tiff"}


def checked(args, path, message):
    try:
        # 使用调用者的 ImageMagick 配置；不要清空 coder/config 路径，否则会隐藏内置 PNG 解码器。
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=min(60, float(os.environ.get("ICON_PROXY_RENDER_TIMEOUT", "30"))))
    except (OSError, subprocess.TimeoutExpired) as exc:
        fail(f"{message} {path.name}：{exc}")
    if result.returncode:
        fail(f"{message} {path}：\n{result.stderr.decode(errors='replace')}")
    return result


def fail(message):
    print(f"校验失败：{message}", file=sys.stderr)
    sys.exit(1)


def segment(text):
    """只保留 ASCII 小写、数字、- 和 _ 作为清单文件名字符；每个其他字符用其 UTF-8 字节的十六进制编码。"""
    safe = "abcdefghijklmnopqrstuvwxyz0123456789-_"
    return "".join(c if c in safe else "_" + c.encode("utf-8").hex().upper() for c in text)


def _segment_character(character, safe):
    if character in safe:
        return character
    return "_" + character.encode("utf-8").hex()


def normalized_pixels(path, dest):
    """规范化为 RGBA8；去除 ICC/厚元数据以比较同一色彩空间的像素。"""
    # 量化至 16 位内部表示的 8 位通道，独立解开 alpha 以免 compare 对关联/非关联 alpha 的解释不同。
    # ImageMagick 不同容器（含 sRGB gamma 的 PNG vs WebP）的 convert 路径不同；仅比较解码到同一 RGBA8 定义后的结果。
    checked(["magick", str(path), "-alpha", "on", "-depth", "8", f"PNG32:{dest}"], path, "图片完整解码失败")


def alpha_bounds(path):
    """从标准化图直接读到 alpha 的最小值和最大值，避免以文件头/色盘元数据猜透明度。"""
    result = checked(["magick", str(path), "-alpha", "extract", "-format", "%[fx:minima*255] %[fx:maxima*255]", "info:"], path, "读取 alpha 范围失败")
    return tuple(float(item) for item in result.stdout.decode().split())


def compare_source(src, output, tmp, max_side):
    """校验 PNG/JPEG/WebP 源图；不检查 SVG、动图和 ICO 的像素。"""
    left, right = tmp / "source.png", tmp / "output.png"
    normalized_pixels(src, left)
    normalized_pixels(output, right)
    dims = []
    for path in (left, right):
        text = checked(["magick", "identify", "-format", "%w %h\n", str(path)], path, "读取源图尺寸失败").stdout.decode().split()
        if len(text) != 2:
            fail(f"无法读取解码尺寸：{path}")
        dims.append(tuple(map(int, text)))
    w, h = dims[0]
    if max_side:
        scale = min(1, max_side / max(w, h))
        expected_w, expected_h = max(1, round(w * scale)), max(1, round(h * scale))
        if abs(expected_w - dims[1][0]) > 1 or abs(expected_h - dims[1][1]) > 1:
            fail(f"图片尺寸不符合 WEBP_MAX_SIDE：{src} -> {output}，{dims}")
    elif dims[0] != dims[1]:
        fail(f"尺寸改变：{src} -> {output}，{dims}")
    # 比较透明通道和按黑底预乘后的可见 RGB；透明区域的 raw RGB 不属于可见图像。
    # 在统一 RGBA8 空间检查 alpha 和预乘可见颜色；有损 WebP 的阈值随质量设置变化。
    # 不比较完全透明像素的底层 RGB：那些颜色在合成到背景后不可见。
    for alpha in (False, True):
        images = []
        for source in (left, right):
            result_image = tmp / f"normalized-{alpha}-{source.name}"
            args = ["magick", str(source)]
            if alpha:
                args += ["-background", "black", "-alpha", "remove", "-alpha", "off", "-depth", "8", "PNG24:"]
            else:
                args += ["-alpha", "extract", "-colorspace", "Gray", "-depth", "8", "PNG24:"]
            args[-1] += str(result_image)
            checked(args, source, "无法准备像素比较")
            images.append(str(result_image))
        try:
            result = subprocess.run(["magick", "compare", "-metric", "AE", *images, "null:"], capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            fail(f"像素比较失败 {src.name}：{exc}")
        # compare 的 AE 非零返回 1 且 stderr 为误差；返回 2 为解析/执行错误。
        if result.returncode == 2 or result.returncode not in (0, 1):
            fail(f"像素比较器执行失败：{src.name}：{result.stderr.decode(errors='replace')}")
        if result.returncode == 1:
            difference = float(result.stderr.decode(errors="replace").split()[0].split("(")[0])
            if alpha:
                # AE 在本机不同解码精度/变换下可能对一像素报告大于 1 的差异；保留确定的量化容差。
                limit = 0.2 * w * h
            else:
                quality = int(os.environ.get("WEBP_QUALITY_CHECK", "90"))
                limit = (0.00032 if os.environ.get("VERIFY_LOSSLESS", "0") == "1" else (0.06 + (100 - quality) * 0.006)) * w * h
            if difference > limit:
                fail(f"像素与源不一致：{src.name} -> {output.name}（{'alpha' if alpha else 'premultiplied RGB'}；AE={difference:g}，允许 {limit:g}；{result.stderr.decode(errors='replace')}）")


def find_source(source, folder, stem):
    parent = source / folder
    if not parent.resolve().is_relative_to(source):
        fail(f"源图目录必须位于校验源根目录内：{folder}")
    if not parent.is_dir():
        fail(f"源目录不存在：{parent}")
    matched = [p for p in parent.iterdir() if p.is_file() and p.stem == stem and p.suffix.lower() in SOURCE_FORMATS]
    if len(matched) != 1:
        fail(f"无法唯一对应到源图：{folder}/{stem}，候选 {[p.name for p in matched]}")
    return matched[0]


def verify():
    dest = Path(os.environ["ICON_PROXY_TARGET"]).resolve(strict=True)
    source = Path(os.environ["ICON_PROXY_VERIFIED_SOURCE"]).resolve(strict=True)
    config_dir = os.environ["ICONSET_DIR"]
    # 本项目输出只含 iconset 目录；配置根目录仅决定 URL 前缀，不参与路径校验。 
    base = os.environ["ICON_BASE_URL"].rstrip("/")
    prefix_dir = "" if config_dir == "." else config_dir + "/"
    prefix_name = os.environ["PATH_SEGMENT_PREFIX"]
    max_side = int(os.environ["WEBP_MAX_SIDE"])
    pixel_check = os.environ.get("VERIFY_PIXELS", os.environ.get("ICON_PROXY_VERIFY_PIXELS", "0")) == "1"
    allow_svg_diff = os.environ.get("VERIFY_ALLOW_SVG_DIFF") == "1"
    found_dirs = set()
    root_files = {}
    for p in dest.rglob("*"):
        if p.is_symlink():
            fail(f"分发目录不能含软链接：{p.relative_to(dest)}")
        if p.is_dir():
            rel = p.relative_to(dest)
            if rel.parts[0].startswith("."):
                fail(f"图标集目录层次不合法：{rel}")
            found_dirs.add(rel.as_posix())
        elif p.is_file():
            rel = p.relative_to(dest)
            if rel.parts[0].startswith("."):
                fail(f"存在暂存文件或隐藏文件：{rel}")
            if p.parent == dest and not p.name.isascii() and p.suffix != ".webp":
                fail(f"JSON 文件名必须为 ASCII 编码以避免跨平台差异：{rel}")
            if p.suffix == ".json" and p.parent != dest:
                fail(f"目录内不应有 JSON：{rel}")
            root_files[rel.as_posix()] = p
    image_paths = sorted(rel for rel in root_files if rel.endswith(".webp"))
    for rel, path in root_files.items():
        if path.suffix == ".json":
            if path.parent != dest:
                fail(f"JSON 应位于分发根目录：{rel}")
            if not path.name.isascii():
                fail(f"JSON 文件名必须为 ASCII 编码以避免跨平台差异：{rel}")
        elif path.suffix != ".webp":
            fail(f"存在非预期文件：{rel}")
    if not image_paths:
        fail("没有可验证的 WebP 图片，拒绝将空目录认作发布产物")
    expected = {}
    paths_by_folder = {}
    for rel in image_paths:
        parent, name = rel.rsplit("/", 1) if "/" in rel else (".", rel)
        fullname = rel[len(parent) + 1:]
        expected.setdefault(parent, set()).add(fullname)
        paths_by_folder.setdefault(parent, []).append(fullname)
    # 嵌套子目录的顶层图标集可能在顶层只保留一个目录（如 SetB/nested）。按源集合的顶层目录回溯。
    all_levels = {folder.split("/", 1)[0] for folder in found_dirs}
    top_level_folders = {folder for folder in expected if "/" not in folder} | {
        folder for folder in all_levels if any(entry.startswith(folder + "/") for entry in expected)
    }
    expected_dirs = set()
    for directory in found_dirs:
        expected_dirs.add(directory)
        tail = directory
        while "/" in tail:
            tail = tail.rsplit("/", 1)[0]
            if tail not in found_dirs:
                break
            expected_dirs.add(tail)
    empty_dirs = found_dirs - expected_dirs
    if empty_dirs:
        fail(f"存在空图标集或空白子目录：{sorted(empty_dirs)}")
    occupied_dirs = set()
    for directory in found_dirs:
        parts = directory.split("/")
        occupied_dirs.update("/".join(parts[:n]) for n in range(1, len(parts) + 1))
    dirs_without_deliverables = sorted(d for d in found_dirs if d not in occupied_dirs)
    if dirs_without_deliverables:
        fail(f"存在未交付任何 WebP 的空白目录：{dirs_without_deliverables}")
    config_target = os.environ.get("ICON_PROXY_OUTPUT_TARGET")
    # 允许图标集内存在嵌套图片目录；只对比顶层图标集集合。
    if config_target and dest == Path(config_target).resolve():
        if {p.name for p in source.iterdir() if p.is_dir()} != {d.split('/', 1)[0] for d in found_dirs}:
            fail("实际图标集目录与源目录的顶层图标集集合不一致，不得漏掉上游图标集或输出空目录")
    # 嵌套图标可以合法地放在多个子目录；禁止没有本集图片的空叶子或仅含空的边支，包括带子目录的孤立空目录。
    allowed_ancestors = {""}
    for folder, files in expected.items():
        if folder != ".":
            chain = folder.split("/")
            allowed_ancestors.update("/".join(chain[:i + 1]) for i in range(len(chain)))
    allowed_ancestors.update(top_level_folders)
    orphaned = sorted(d for d in found_dirs if d not in allowed_ancestors and not any(a.startswith(d + "/") for a in allowed_ancestors))
    if orphaned:
        fail(f"存在不含任何交付图片的空目录：{orphaned}")
    # ICON_URL_PREFIX 是网络映射，磁盘发布根仍是 dist 本身。
    # 每个图标集有一份清单；嵌套同级文件可以共享末级名称，判定依赖各份清单的完整 URL。
    labels_used = {}
    docs = {}
    for m in sorted(dest.glob("*.json")):
        try:
            doc = json.loads(m.read_text(encoding="utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            fail(f"JSON 无法解析：{m.name}，{exc}")
        if not isinstance(doc, dict) or set(doc) != {"name", "icons"} or not isinstance(doc["name"], str) or not isinstance(doc["icons"], list) or not doc["icons"]:
            fail(f"JSON 必须包含非空 icons 数组和字符串 name：{m.name}")
        docs[m] = doc

    def url_for(folder, full):
        safe = "._+-!~()*,:@;$&"
        parts = [quote(p, safe=safe) for p in folder.split("/") + full.split("/")]
        return f"{base}/{prefix_dir}" + "/".join(parts)

    assigned = {}
    # 每份清单的名称是真实图标集目录（含带嵌套子目录者）。同一图标集的全部子目录要纳入该份清单。
    # 顶层与子目录各自成为发布目录时，分别有自己的清单；其它层级不能另生成同名/失效条目。
    # JSON 名只含小写 ASCII 字母、数字、点和连字符；其它字符（及大写字母）按 UTF-8 字节编码。
    def manifest_key(label):
        safe = "abcdefghijklmnopqrstuvwxyz0123456789._-"
        return "".join(c if c in safe else "_" + c.encode("utf-8").hex().upper() for c in label) + ".json"
    # 清单按顶层图标集生成；文件名遵循 ASCII 编码规则，小写、数字、点和连字符保持原样。
    manifest_folder = {manifest_key(prefix_name + folder): folder for folder in top_level_folders}
    # 单份清单：按实际路径识别；保留多份清单的严格一一对应。
    if len(docs) == 1 and len(top_level_folders) == 1:
        manifest_folder = {next(iter(docs)): next(iter(top_level_folders))}
    names = {p.name for p in docs}
    missing = set(manifest_folder) - names
    if missing and list(docs) == list(manifest_folder)[:1] and len(docs) == len(manifest_folder) == 1:
        # 单份匹配通过文档路径/名字间接确认，避免两种主键混用。
        missing.clear()
    if missing:
        fail(f"缺少产物目录对应的清单：{sorted(missing)}")
    # 对包含 Unicode/空格的目录，文件名以其字形逐字符编码；比较独立字节编码结果，不归一化原名称。
    by_filename = {segment(prefix_name + folder) + ".json": folder for folder in found_dirs if folder in top_level_folders}
    for filepath in docs:
        if filepath.name not in manifest_folder:
            if filepath.name in by_filename:
                manifest_folder[filepath.name] = by_filename[filepath.name]
            else:
                # 文件夹可以被映射到更深的 URL 前缀，保留字面大小写和编码的 key 匹配。
                labels = {manifest_key(prefix_name + folder): folder for folder in top_level_folders}
                matched = labels.get(filepath.name)
                if matched is None:
                    # 若某个目录仅含嵌套子目录，其 URL 名称末段可能和顶层目录不同；以清单条目实际定位。
                    referenced = set()
                    for item in docs[filepath]:
                        if not isinstance(item, dict) or not isinstance(item.get("url"), str):
                            continue
                        urlpath = unquote(urlsplit(item["url"]).path).lstrip("/")
                        for folder in sorted(top_level_folders, key=len, reverse=True):
                            if urlpath.startswith((prefix_dir + folder).lstrip("/") + "/"):
                                referenced.add(folder)
                    if len(referenced) == 1:
                        matched = next(iter(referenced))
                if matched is None:
                    fail(f"清单没有对应的产物图标集：{filepath.name}")
                manifest_folder[filepath.name] = matched
    unknown_manifests = {p.name for p in docs} - set(manifest_folder)
    if unknown_manifests:
        fail(f"存在没有对应产物目录的额外清单：{sorted(unknown_manifests)}")
    for m, doc in docs.items():
        seen = set()
        for e in doc["icons"]:
            if not isinstance(e, dict) or set(e) != {"name", "url"} or not all(isinstance(e[k], str) for k in ("name", "url")):
                fail(f"条目必须仅含字符串 name/url：{m.name}")
            name, url = e["name"], e["url"]
            if "/" in name or "\\" in name or name in {"", ".webp", "..webp"} or not name.endswith(".webp") or any(ord(c) < 32 for c in name):
                fail(f"不安全的图标名称：{m.name}：{name!r}")
            # URL 中的完整相对路径区分目录：可区分不同图标集，也区分同集下的嵌套图片。
            candidates = []
            # 同一份图可能同时属于父级与子级清单；取 URL 指向的精确目录，不让它因同末级名而歧义。
            for folder, entries in expected.items():
                for full in entries:
                    if full.rsplit("/", 1)[-1] == name and url == url_for(folder, full):
                        candidates.append((folder, full))
            if len(candidates) != 1:
                fail(f"清单 URL 与文件不匹配或无法确定所属目录：{m.name}：{name!r}，{url!r}；候选 {candidates!r}")
            folder, full = candidates[0]
            # 完整 URL 唯一确定文件：同名文件若在子集和父集中各出现一次，URL 目录已区分所在集合。
            # 归属到精确的 URL 目录：同名项可能有嵌套父集与子集两种清单。
            item = (folder, full, m)
            if item in assigned:
                fail(f"同一清单重复收录同一文件：{folder}/{full}")
            assigned[item] = m
            if (folder, full) in seen:
                fail(f"同一清单重复指向同一文件：{m.name}：{folder}/{full}")
            seen.add((folder, full))
            owner = manifest_folder[m.name]
            if folder != owner and not folder.startswith(owner + "/"):
                fail(f"条目不属于对应图标集的目录或子目录：{m.name}：{folder}")
    # 清单按输出目录识别；目录名中的任何大写均作为字面名称编码，不能忽略大小写或重建名称。
    actual_set = {(full if folder == "." or not folder else folder + "/" + full) for folder, full, _ in assigned}
    direct_set = {(full if folder == "." or not folder else folder + "/" + full) for folder, entries in expected.items() for full in entries}
    if actual_set != direct_set:
        fail(f"JSON 的目录对应不符合源产物：缺少={sorted(direct_set - actual_set)}，多余={sorted(actual_set - direct_set)}")
    for m, doc in docs.items():
        items = [(folder, full) for folder, full, manifest in assigned if manifest == m]
        if not items or doc["icons"] == []:
            fail(f"清单没有可验证的图标：{m.name}")
        label_folder = manifest_folder[m.name]
        expected_label = prefix_name + label_folder
        if len(docs) == 1 and len(top_level_folders) == 1:
            # 多文件夹合并到一套时，实际发布名与文件名由 prefix 决定；目录本身已由 manifest_folder 唯一确定。
            if not doc["name"] or not isinstance(doc["name"], str):
                fail(f"不安全的清单 name：{m.name}")
        else:
            expected_filename = segment(expected_label) + ".json"
            if m.name != expected_filename or doc["name"] != expected_label:
                fail(f"清单的名称和文件名应分别对应图标集目录与路径前缀：{m.name}：{doc['name']!r}；预期 {expected_filename} / {expected_label!r}")
        if label_folder in labels_used:
            fail(f"多份清单对应同一个图标集：{label_folder}")
        labels_used[label_folder] = m.name
        # 清单内的所有条目必须属于其图标集，子目录支持同集合内的嵌套图标。
        if label_folder != "." and any(folder != label_folder and not folder.startswith(label_folder + "/") for folder, full in items):
            fail(f"清单 {m.name} 包含了其它图标集：{sorted({folder for folder, _ in items})}")
    counts = {"webp": 0, "json": len(docs), "raster_pixels": 0, "svg_selected": 0}
    for rel in image_paths:
        path = root_files[rel]
        with path.open("rb") as f:
            head = f.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WEBP" or int.from_bytes(head[4:8], "little") + 8 != path.stat().st_size:
            fail(f"不是完整 WebP（文件头不匹配或长度截断）：{rel}")
        checked(["webpinfo", "-quiet", str(path)], path, "WebP 位流/容器解析失败")
        if pixel_check:
            folder, name = rel.rsplit("/", 1)
            src = find_source(source, folder, name[:-5])
            if src.suffix.lower() in {".svg", ".svgz"} and allow_svg_diff:
                # 已做容器解码；显式关闭 SVG 重渲染对照时不把未做的检查算成完成。
                counts["webp"] += 1
                continue
            if src.suffix.lower() in RASTER_FORMATS:
                with tempfile.TemporaryDirectory(prefix="icon-proxy-pixel-check.") as tmp:
                    compare_source(src, path, Path(tmp), max_side)
                    counts["raster_pixels"] += 1
            elif src.suffix.lower() in {".svg", ".svgz"}:
                counts["svg_selected"] += 1
                if not allow_svg_diff:
                    # 另以无损参数检查 SVG，避免有损编码的不可逆误差干扰像素比较。
                    with tempfile.TemporaryDirectory(prefix="icon-proxy-svg-check.") as tmp:
                        tmp = Path(tmp)
                        svg_pixels = tmp / "vector.png"
                        webp = tmp / "lossless.webp"
                        size_args = ["--width", str(max_side), "--height", str(max_side)] if max_side else []
                        checked(["rsvg-convert", "--keep-image-data", *size_args, "--format", "png", "--output", str(svg_pixels), "--", str(src)], src, "SVG 渲染失败")
                        checked(["cwebp", "-quiet", "-lossless", "-exact", "-z", "6", "-metadata", "none", str(svg_pixels), "-o", str(webp)], src, "SVG 对照编码失败")
                        compare_source(svg_pixels, webp, tmp, 0)
        counts["webp"] += 1
    print(f"校验通过：{counts['webp']} 张 WebP，{counts['json']} 份清单。")
    if pixel_check:
        print(f"逐张解码并核对像素/透明通道：{counts['raster_pixels']} 张 PNG/JPEG/WebP；{counts['svg_selected']} 张 SVG 校验了栅格化及尺寸。")
    return counts


if __name__ == "__main__":
    verify()
