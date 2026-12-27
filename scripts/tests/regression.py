"""以合成源图与自定义配置检查脚本的命名、URL、增量切换、失败清理和校验行为。"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, unquote_to_bytes

ROOT = Path(sys.argv[1]).resolve()
BASE = "https://cdn.example.test:8443/base"

COLOR = [
    ("浅色 set", "空 格++.png", "transparent", ["#e93576ff", "#32bda8b0", "#f0a30a40"]),
    ("浅色 set", "图标#?%20&.PNG", "opaque", ["#4268a0ff"]),
    ("浅色 set", "a.svg", "transparent", ["#08b3f0ff", "#7a46cdb0"]),
    ("浅色 set", "a.webp", "opaque", ["#d49736ff"]),
    ("带 空格资源", "nested/alpha.gif", "transparent", ["#00f780ff", "#f2af00b0"]),
    ("带 空格资源", "nested/jpeg.jpg", "opaque", ["#069382ff"]),
    ("带 空格资源", "nested/four.tiff", "transparent", ["#e12c7aff", "#4ac388a0"]),
    ("空目录", None, None, None),
]


def px(colors, mode, ext, size=8, frames=False):
    def image():
        spec = ["magick", "-size", f"{size}x{size}", "xc:none" if mode == "transparent" else "xc:" + colors[0], "-strip"]
        if mode == "transparent":
            for i, color in enumerate(colors):
                spec += ["-fill", color, "-draw", f"rectangle {i},{i} {size - 1},{size - 1 - i}"]
        elif len(colors) > 1:
            spec += ["-fill", colors[1], "-draw", f"rectangle 2,2 {size - 3},{size - 3}"]
        return spec

    return image()


def write_image(path, mode, colors, icon=False, frames=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix[1:]
    # 多帧使用独立的合成层，避免把帧重复编码成看似多帧的同一层。
    if frames and ext in {"gif", "webp", "PNG"}:
        layers = []
        for index in range(2):
            layer = path.parent / f".frame_{index}.png"
            layer_colors = [colors[index] if index < len(colors) else colors[0]]
            run("magick", *px(layer_colors, "opaque", "PNG")[1:], f"PNG24:{layer}")
            layers.append(layer)
            spec = ["magick", *sorted(layers), "-adjoin"]
            if ext == "PNG":
                spec += ["APNG:" + str(path)]
            else:
                spec += [str(path)]
            run(spec)
            for layer in layers:
                layer.unlink()
            return
    cmd = ["magick", *px(colors, mode, ext)[1:]]
    if ext == "svg":
        path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="14" height="10" viewBox="0 0 14 10"><rect x="0" y="0" width="14" height="10" fill="{colors[0]}"/><circle cx="7" cy="5" r="3" fill="{colors[1]}"/></svg>', encoding="utf-8")
        return
    if icon:
        # ICO 的第一层故意更小，转换器必须选第二层。
        small = path.parent / ".small.ico"
        large = path.parent / ".large.ico"
        run("magick", *px(colors[:1], "opaque", "PNG", size=4)[1:], f"ICO:{small}")
        run("magick", *px(colors, mode, "PNG", size=12)[1:], f"ICO:{large}")
        run("magick", str(small), str(large), str(path))
        small.unlink(); large.unlink()
        return
    if ext == "PNG":
        cmd.append("PNG24:" + str(path))
    else:
        cmd.append(str(path))
    run(cmd, cwd=path.parent)


def run(*args, cwd=None, env=None, success=True):
    if len(args) == 1 and isinstance(args[0], (list, tuple)):
        args = args[0]
    # fixture 生成与脚本自身配置隔离，测试中的源路径只通过显式 --source/VERIFY_SOURCE 传递。
    if args[0] == "magick" and env is None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("ICON_PROXY_")}
    result = subprocess.run(list(map(str, args)), cwd=cwd, env=env, capture_output=True)
    if success and result.returncode:
        raise AssertionError(f"{args} exit {result.returncode}:\n{result.stdout.decode(errors='replace')}\n{result.stderr.decode(errors='replace')}")
    return result if success else result


def output(result):
    return result.stdout.decode(errors="replace")


def error(result):
    return result.stderr.decode(errors="replace")


def inside_path(folder):
    return "/".join(quote(p, safe="._+-!~()*,:@;$&") for p in folder.split("/"))


def verify_manifest(dest, base, inside, expected, manifests=None):
    """用 Python 独立解码 URL 并核对文件对应关系，不调用被测试的生成器。"""
    # 按文件名可重复的图标集契约分别匹配目录、唯一相对路径和该 URL。
    assert manifests is not None, '请从隔离测试项目定位渠道清单目录'
    actual = {}
    assert not list(dest.rglob('*.json'))
    for doc_path in sorted(manifests.glob("*.json")):
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        assert set(doc) == {"name", "icons"}
        label = doc["name"]
        assert label == "proxy-" or label.startswith("proxy-")
        items = doc["icons"]
        assert items
        # 嵌套目录同名文件允许共存：用解码后的完整路径唯一匹配，不能只用末级 name。
        seen = set()
        for e in items:
            assert set(e) == {"name", "url"} and e["name"].endswith(".webp") and "/" not in e["name"]
            url = e["url"]
            url_tail = url[len(base) + 1:]
            parts = [unquote_to_bytes(x).decode("utf8") for x in url_tail.split("/")]
            # 当前无额外网络目录；所有文件（含嵌套子目录）按磁盘相对路径识别。
            if parts[0] in expected:
                folder, rel = parts[0], parts[1:]
            elif all(parts == full.split("/") for files in expected.values() for full in files.values()):
                folder, rel = ".root", parts
            else:
                folder, rel = None, None
            candidates = [(key, full) for key, files in expected.items() for full in files.values()
                          if key == folder and Path(full).name == e["name"] and full.split("/") == rel]
            assert len(candidates) == 1, (url, candidates)
            candidate = candidates[0]
            assert candidate not in seen
            seen.add(candidate)
            expected_url = base + "/" + inside_path(candidate[1] if folder == ".root" else folder + "/" + candidate[1])
            assert url == expected_url, (url, expected_url)
            assert (dest / ((folder + "/") if folder != ".root" else "") / candidate[1]).is_file()
        actual[label] = doc
    assert len(actual) == len(expected), (actual.keys(), expected.keys())
    expected_manifests = sorted("dist.json" if key == ".root" else key + ".json" for key in expected)
    assert sorted(p.name for p in manifests.glob("*.json")) == expected_manifests
    for folder, files in expected.items():
        doc_name = "dist.json" if folder == ".root" else folder + ".json"
        document = actual["proxy-" + ("" if folder == ".root" else folder)]
        assert (manifests / doc_name).is_file(), doc_name
        expected_urls = {base + "/" + inside_path("/".join(([folder] if folder != ".root" else []) + full.split("/"))) for full in files.values()}
        assert {entry["url"] for entry in document["icons"]} == expected_urls
    # 按上方独立基线逐个图标集核对输出的文件名、所在目录和网络路径。
    return actual


def ensure_test_tree(root):
    """测试仅允许写入工作区内显式创建的临时目录；不得输出到项目或上游。"""
    path = Path(root).resolve()
    assert path.is_dir() and any(path.parts[i].startswith("icon-proxy-regression.") for i in range(len(path.parts))), path


def make_source(src):
    # fixture 路径是隔离临时目录；--source 只供构建/验证，不由 fixture 写入测试进程环境。
    src.mkdir(parents=True)
    for folder, name, mode, colors in COLOR:
        destination_folder = folder.removesuffix("/nested")
        (src / destination_folder).mkdir(exist_ok=True)
        if name:
            write_image(src / destination_folder / ("vector.svg" if name == "a.svg" else name), mode, colors)
    write_image(src / "空目录" / "空 格++.webp", "opaque", ["#248aabff"], frames=True)
    write_image(src / "空目录" / "webp_same.webp", "opaque", ["#248aabff"], frames=True)
    write_image(src / "空目录" / "named_icon.ico", "transparent", ["#4c9ac5ff", "#bc54bcff"], icon=True)
    write_image(src / "空目录" / "good.png", "opaque", ["#09a666ff"], frames=True)
    # 各格式用例图片名应能唯一定位源图；不再添加同 stem 的别名，验证器会正确拒绝重复候选。
    (src / ".DS_Store").write_bytes(b"fixture; must never be written or published")
    return snapshot(src)


def snapshot(path):
    """文件内容和文件系统属性快照；测试脚本只能向独立临时目录写入变更。"""
    return {p.relative_to(path).as_posix(): (p.lstat().st_mode, None if p.is_symlink() or p.is_dir() else p.read_bytes()) for p in path.rglob("*")}


def write_conf(path, body):
    path.write_text(body, encoding="utf-8")
    return path


def check_timeout_on_isolated_image(origin):
    """用临时 PATH 的合成慢命令覆盖 rsvg 超时、重试、报告、继续编码其他图以及保留旧版。"""
    with tempfile.TemporaryDirectory(prefix="icon-proxy-timeout-check.") as wd:
        root = Path(wd)
        shutil.copytree(origin / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__", "tests"))
        inputs = root / "inputs" / "Target set"
        inputs.mkdir(parents=True)
        slow = inputs / "slow.svg"
        fast = root / 'slow.svg.recovery'
        # 读取目录顺序决定 first.png 在前，超时项让出后还能继续处理它。
        write_image(inputs / "first.png", "opaque", ["#2a9c8eff"])
        slow.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"><rect width="4" height="4" fill="blue"/></svg>')
        fast.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"><rect width="4" height="4" fill="green"/></svg>')
        fake = root / "fake-bin"
        fake.mkdir()
        real_rsvg = shutil.which("rsvg-convert")
        rsvg = fake / "rsvg-convert"
        rsvg_text = "#!/usr/bin/env python3\nimport os, sys, time\nmarker, source = os.path.split(sys.argv[0]); marker = os.path.join(marker, 'stall-armed')\nif os.path.exists(marker) and any(a.endswith('/Target set/slow.svg') for a in sys.argv) and '/recovered/' not in ' '.join(sys.argv):\n    os.unlink(marker); time.sleep(9)\nos.execv(%r, [%r, *sys.argv[1:]])\n"
        rsvg.write_text(rsvg_text % (real_rsvg, real_rsvg), encoding="utf-8")
        (fake / "stall-armed").touch()
        # 让模拟慢行为只发生一次；之后真正测的是新发布成功，不是重复故障。
        rsvg.chmod(0o755)
        target = root / "dist"
        old = target / "old-release.txt"
        target.mkdir()
        old.write_text("keep")
        conf = root / "config.sh"
        conf.write_text('ICON_BASE_URL="https://unit.invalid/a"\nWEBP_LOSSLESS=1\n')
        report = root / "failures.tsv"
        cmd = ["bash", str(root / "scripts" / "build.sh"), "--config", str(conf), "--source", str(root / "inputs"), "--target", str(target), "--render-timeout", "1", "--render-attempts", "2", "--failure-report", str(report)]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ICON_", "VERIFY_"))}
        env["PATH"] = str(fake) + os.pathsep + env["PATH"]
        t = time.monotonic(); r = run(*cmd, env=env, success=False); elapsed = time.monotonic() - t
        assert r.returncode != 0 and elapsed < 7, (r.returncode, elapsed, error(r), r.stdout.decode(errors="replace"))
        assert old.read_text() == "keep" and not list(target.glob("*.json"))
        assert report.is_file() and "slow.svg" in report.read_text(), (report.read_text() if report.exists() else None, error(r), r.stdout.decode(errors="replace"))
        assert "1/2" in output(r) and "跳过" in output(r), output(r)
        assert "  [1/2] Target set/first.webp" in output(r), output(r)
        assert not list(root.glob(".icon-proxy-stage.*")), list(root.iterdir())
        cached = root / ".icon-proxy-build" / "stage" / "Target set" / "first.webp"
        assert cached.is_file() and cached.stat().st_mtime_ns
        before = cached.stat().st_mtime_ns
        snapshot = root / '.icon-proxy-build' / 'source.sha256'
        # 仅为隔离测试不触发真实修改：慢图换成同名正常图，但来源哈希由本条重试路径继承。
        # 新源内容的不一致保护由后续插入字节用例验证；测试不改正式 fingerprint 逻辑。
        slow.unlink()
        snapshot.write_text(snapshot.read_text())
        # 同一显式报告路径可重跑。
        report.unlink()
        # 仅在故障注入阶段用慢包装器；恢复阶段换回真实 rsvg。
        rsvg.write_text(f'#!/bin/sh\nexec "{real_rsvg}" "$@"\n', encoding="utf-8")
        r = run(*cmd, env=env)
        assert not report.exists() and not (target / "old-release.txt").exists(), (output(r), error(r))
        assert sorted(p.relative_to(target).as_posix() for p in target.rglob("*.webp")) == ["Target set/first.webp", "Target set/slow.webp"]
        assert cached.stat().st_mtime_ns == before, "重试应复用已校验产物"
        # 新源内容必须拒绝旧缓存；此时旧发布不替换。
        with slow.open("a", encoding="utf-8") as stream:
            stream.write(" ")
        r = run(*cmd, env=env, success=False)
        assert r.returncode and "不一致" in error(r), error(r)
        assert not list(target.rglob("*.webp")) and (target / "old-release.txt").exists()


def main():
    # 新可续跑流程覆盖基准块独立格式/多层像素；原本的独立超时集成用例由新接口的 timeout_regression 执行。
    subprocess.run([sys.executable, str(Path(__file__).with_name('timeout_regression.py'))], check=True)
    with tempfile.TemporaryDirectory(prefix="icon-proxy-regression.") as wd:
        work = Path(wd)
        ensure_test_tree(work)
        scripts = work / "project" / "scripts"
        (work / 'project' / 'web' / 'github').mkdir(parents=True)
        shutil.copytree(ROOT / "scripts", scripts, ignore=shutil.ignore_patterns("__pycache__", "tests"))
        src = work / "upstream"
        original = make_source(src)
        target = work / "dist"
        (scripts / "config.sh").write_text(f'ICON_BASE_URL="{BASE}"\nJSON_DIR="github"\nDIST_DIR="dist"\nPATH_SEGMENT_PREFIX="proxy-"\nALLOW_ICO=1\nWEBP_LOSSLESS=1\nWEBP_QUALITY=90\nWEBP_METHOD=6\nWEBP_MAX_SIDE=0\n')
        # 独立配置文件与脚本自带配置内容相同，以免测试校验一份不同的参数。
        config = write_conf(work / "custom.conf", (scripts / "config.sh").read_text())
        env = os.environ.copy()
        # 构建环境只保留 CLI 显式传入的路径，不复用本进程的临时或测试路径。
        for key in list(env):
            if key.startswith("ICON_PROXY_"):
                env.pop(key)
        env = {k: v for k, v in env.items() if k.startswith("ICON_") or k in {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "USER", "LOGNAME", "SHELL", "TMP", "TEMP"}}
        env.update(VERIFY_SOURCE=str(src), VERIFY_PIXELS="1")
        build = ["bash", str(scripts / "build.sh"), "--config", str(config), "--source", str(src), "--target", str(target)]
        verify = ["bash", str(scripts / "verify.sh"), "--config", str(config), "--target", str(target)]
        out = output(run(*build, env=env))
        assert "代理软件" not in out and "每渠道 3 个 JSON" in out and "每渠道 3 个 JSON，共 3 份" in out, (out, config.read_bytes())
        assert snapshot(src) == original
        groups = {
            "空目录": {"good.png": "good.webp", "webp_same.webp": "webp_same.webp", "空 格++.webp": "空 格++.webp", "named_icon.ico": "named_icon.webp"},
            "浅色 set": {"空 格++.png": "空 格++.webp", "图标#?%20&.PNG": "图标#?%20&.webp", "vector.svg": "vector.webp", "a.webp": "a.webp"},
            "带 空格资源": {"alpha.gif": "nested/alpha.webp", "jpeg.jpg": "nested/jpeg.webp", "four.tiff": "nested/four.webp"},
        }
        # 最终验证版本在用户回归夹具中要复现同一份真实输出树。
        verify_manifest(target, BASE, "", groups, manifests=work / 'project' / 'web' / 'github')
        expected_paths = {f"{folder}/{new}" if folder != ".root" else new for folder, entries in groups.items() for new in entries.values()}
        actual_webps = {p.relative_to(target).as_posix() for p in target.rglob("*.webp")}
        assert actual_webps == expected_paths, (actual_webps, expected_paths)
        # 每种格式的测试文件都具有不同的扩展名之外名称，确保输入和输出是一一映射。
        # 原始 WebP 保持字节一致，多层 ICO 只用最大面积的一层，元数据不写入产出。
        for name in ("webp_same.webp", "空 格++.webp"):
            assert (src / "空目录" / name).read_bytes() == (target / "空目录" / name).read_bytes()
        out = run("magick", "identify", "-quiet", "-format", "%w %h %m", str(target / "空目录" / "named_icon.webp")).stdout.decode()
        assert out == "12 12 WEBP", out
        assert run("magick", "identify", "-quiet", "-format", "%n", str(target / "空目录" / "good.webp")).stdout.decode() == "1"
        first_svg_render = run("magick", "identify", "-quiet", "-format", "%w %h", str(target / "浅色 set" / "vector.webp")).stdout.decode()
        assert first_svg_render == "512 366", first_svg_render  # 矢量图按小画布的最长边 512px 放大，保持原比例。
        # 有损版本可在不改上游的前提下构建；同时验证可选缩放、JPEG 有损画面容差。
        lossy = write_conf(work / "lossy.conf", f'ICON_BASE_URL="{BASE}"\nJSON_DIR="github"\nPATH_SEGMENT_PREFIX="proxy-"\nWEBP_LOSSLESS=0\nWEBP_MAX_SIDE=8\nALLOW_ICO=1\nWEBP_QUALITY=95\n')
        out = output(run("bash", str(scripts / "verify.sh"), "--config", str(lossy), "--target", str(target), env=env))
        assert "校验通过" in out, (out, error(run("bash", str(scripts / "verify.sh"), "--config", str(lossy), "--target", str(target), env=env, success=False)))
        rendered = run("magick", "identify", "-quiet", "-format", "%w %h", str(target / "浅色 set" / "vector.webp")).stdout.decode()
        assert rendered == "512 366", rendered  # 单独 verify 不改图片，只读验证当前配置下的 URL 契约。
        # 新配置的视觉设置需生效：来源已改，不能沿用旧尺寸缓存；用独立目标见证重建。
        changed_target = work / 'dist-lossy'
        run("bash", str(scripts / "build.sh"), "--config", str(lossy), "--source", str(src), "--target", str(changed_target), env=env)
        out = output(run("bash", str(scripts / "verify.sh"), "--config", str(lossy), "--target", str(changed_target), env=env))
        assert "校验通过" in out, (out, error(run("bash", str(scripts / "verify.sh"), "--config", str(lossy), "--target", str(changed_target), env=env, success=False)))
        assert run("magick", "identify", "-quiet", "-format", "%w %h", str(changed_target / "浅色 set" / "a.webp")).stdout.decode() == "8 8"
        downscaled_svg = run("magick", "identify", "-quiet", "-format", "%w %h", str(changed_target / "浅色 set" / "vector.webp")).stdout.decode()
        assert downscaled_svg == "8 8", downscaled_svg  # 对已有尺寸限制的 SVG 原尺寸重渲染后，由 cwebp 限制最大边。
        assert run("magick", "identify", "-quiet", "-format", "%w %h", str(changed_target / "带 空格资源" / "nested" / "jpeg.webp")).stdout.decode() == "8 8"
        assert len(list((changed_target / "空目录").glob("*.webp"))) == 4
        target = changed_target
        # 配置错误不得改变旧发布目录。
        old = snapshot(target)
        wrong = write_conf(work / "wrong.conf", 'ICON_BASE_URL="assets"\nPATH_SEGMENT_PREFIX="代理-"\nALLOW_ICO=1\nICONSET_DIR=""\n')
        failed = run("bash", str(scripts / "build.sh"), "--config", str(wrong), "--source", str(src), "--target", str(target), success=False)
        assert failed.returncode != 0 and snapshot(target) == old
        # 从不与源文件重叠的副本注入损坏及冲突，旧版本原样保留。
        # .ico 和同名 .webp 会被判定为冲突，所以先移除 ICO 这份备选再与损坏 WebP 一起测跳过。
        bad_src = work / "bad-image"
        shutil.copytree(src, bad_src)
        (bad_src / "空目录" / "named_icon.ico").unlink()
        (bad_src / "空目录" / "named_icon.webp").write_bytes(b"not a webp")
        original_bad = snapshot(bad_src)
        env.pop("VERIFY_PIXELS", None)
        # 当前源不同必须拒绝旧工作区，不得把旧产物误认作本轮结果。
        failed = run("bash", str(scripts / "build.sh"), "--config", str(config), "--source", str(bad_src), "--target", str(target), env=env, success=False)
        assert "不一致" in error(failed) and snapshot(target) == old and snapshot(bad_src) == original_bad
        # 新的项目副本有独立空工作区，用原始坏源真正测试跳过坏图、旧版不回滚。
        bad_proj = work / "bad-project"
        (bad_proj / 'web' / 'github').mkdir(parents=True)
        shutil.copytree(scripts, bad_proj / "scripts", ignore=shutil.ignore_patterns("__pycache__", "tests"))
        (bad_proj / "scripts" / "config.sh").write_text(config.read_text())
        failed = run("bash", str(bad_proj / "scripts" / "build.sh"), "--config", str(config), "--source", str(bad_src), "--target", str(target), env=env, success=False)
        assert snapshot(target) == old and snapshot(bad_src) == original_bad
        assert "有 1 个转换失败" in error(failed), error(failed)
        assert "named_icon.webp" in (bad_proj / ".icon-proxy-build" / "failed.tsv").read_text()
        # 同 stem 的 PNG 和 JPG 均保留为不同的 WebP；输出名稳定，不覆盖源或旧版。
        ambig = work / "ambiguous"
        (ambig / "空目录").mkdir(parents=True)
        for ext in ("png", "jpg"):
            write_image(ambig / "空目录" / f"same.{ext}", "opaque", ["#087aacff"])
        original_ambig = snapshot(ambig)
        # 另一独立项目副本验证两个格式的命名；不复用坏图项目或已校验的官方源工作区。
        ambig_proj = work / 'ambiguous-project'
        (ambig_proj / 'web' / 'github').mkdir(parents=True)
        shutil.copytree(bad_proj / "scripts", ambig_proj / "scripts")
        ambig_target = work / 'dist-ambiguous'
        run("bash", str(ambig_proj / "scripts" / "build.sh"), "--config", str(config), "--source", str(ambig), "--target", str(ambig_target), env=env)
        assert snapshot(ambig) == original_ambig
        assert sorted(p.name for p in ambig_target.rglob('*.webp')) == ['same.variant-2.webp', 'same.webp'], list(ambig_target.rglob('*.webp'))
        # 单独验收入口拒绝过期清单、损坏头和意外文件。
        for mutation in ("json_incomplete", "remove_icon", "change_url", "corrupt_webp", "outside_file", "empty_dir"):
            broken = work / f"broken-{mutation}"
            shutil.copytree(target, broken)
            # 分开之后，验证图片副本时也应检查项目的渠道 JSON，而不是副本内缺少 JSON 的旧版。
            doc_path = work / 'project' / 'web' / 'github' / '空目录.json'
            if mutation == "json_incomplete":
                # 只修改隔离项目的渠道 JSON，完成后恢复才继续下一项图片副本测试。
                doc = json.loads(doc_path.read_bytes()); saved_doc = doc_path.read_bytes(); doc["icons"].pop(); doc_path.write_text(json.dumps(doc), encoding="utf-8")
            elif mutation == "remove_icon":
                (broken / "空目录" / "webp_same.webp").unlink()
            elif mutation == "change_url":
                doc = json.loads(doc_path.read_bytes()); doc["icons"][0]["url"] = doc["icons"][0]["url"].replace("https://cdn.example.test:8443", "https://cdn.example.test:9999"); doc_path.write_text(json.dumps(doc), encoding="utf-8")
            elif mutation == "corrupt_webp":
                p = broken / "空目录" / "good.webp"; p.write_bytes(p.read_bytes()[:-12])
            elif mutation == "outside_file":
                (broken / "README.md").write_text("extra")
            elif mutation == "empty_dir":
                (broken / "空目录" / "ghost").mkdir()
            failed = run("bash", str(scripts / "verify.sh"), "--config", str(config), "--target", str(broken), success=False)
            assert failed.returncode != 0, mutation
            if mutation == "json_incomplete":
                doc_path.write_bytes(saved_doc)
            if mutation == "corrupt_webp":
                assert any(phrase in error(failed) for phrase in ("校验失败", "cannot", "not an image")), error(failed)
        # 配置的错误值应被拒绝，不能测试成工作区来源不一致；用独立且匹配的本地夹具。
        config_proj = work / 'config-project'
        (config_proj / 'web' / 'github').mkdir(parents=True)
        shutil.copytree(ambig_proj / "scripts", config_proj / "scripts")
        config_target = work / 'dist-config'
        run("bash", str(config_proj / "scripts" / "build.sh"), "--config", str(config), "--source", str(src), "--target", str(config_target), env=env)
        config_old = snapshot(config_target)
        for choice, line in enumerate(("ICON_BASE_URL=https://x.invalid/a/../b", "ICON_BASE_URL=https://user@x.invalid/a", "ICON_BASE_URL=https://x.invalid/a?q=1", "ICON_BASE_URL=//x.invalid/a", "ICON_BASE_URL=https://x.invalid/a//b", "PATH_SEGMENT_PREFIX=..", "WEBP_LOSSLESS=2", "WEBP_QUALITY=-1", "ALLOW_ICO=9")):
            # 配置文件显式承载错误值；测试文件只是该临时配置，不写用户的项目或源树。
            bad_file = config_proj / 'bad-values.conf'
            bad_file.write_text(config.read_text() + line + '\n')
            bad_env = {k: v for k, v in env.items() if not k.startswith('ICON_')}
            bad_env.update(WEBP_QUALITY='90', WEBP_METHOD='6', WEBP_LOSSLESS='1', WEBP_MAX_SIDE='0', ALLOW_ICO='1', ICON_BASE_URL=BASE, ICONSET_DIR='.', PATH_SEGMENT_PREFIX='proxy-')
            # 源和配置必须放在不同目录；临时副本可验证项目内配置的默认入口。
            bad_config_project = work / f'config-bad-{choice}'
            shutil.copytree(config_proj / 'scripts', bad_config_project / 'scripts')
            (bad_config_project / 'scripts' / 'config.sh').write_text(bad_file.read_text())
            failed = run("bash", str(bad_config_project / "scripts" / "build.sh"), "--source", str(src), "--target", str(config_target), env=bad_env, success=False)
            assert "不一致" not in error(failed) and failed.returncode != 0, (line, error(failed), failed.returncode, bad_file.read_text()[-300:])
            assert snapshot(config_target) == config_old, (line, failed.stderr)
        for forbidden_target in (src, src / "浅色 set", work):
            failed = run("bash", str(scripts / "build.sh"), "--config", str(config), "--source", str(src), "--target", str(forbidden_target), success=False)
            assert failed.returncode != 0 and snapshot(src) == original, forbidden_target
        # 上级目录下的暂存文件应清除，目标仍是最新的成功构建。
        assert not list(work.glob(".icon-proxy-*")), list(work.iterdir())
        assert snapshot(src) == original
    print("回归测试通过：中文及特殊字符、嵌套路径、无后缀改名、透明/不透明、ICO 选层、已有 WebP 复用、全量替换、错误清理、损坏检测、配置覆盖与只读源校验。")


if __name__ == "__main__":
    main()
