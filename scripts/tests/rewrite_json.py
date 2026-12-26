"""离线批改 JSON 的隔离验收。只读仓库脚本，所有写入在系统临时目录。"""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote


def call(args, ok=True, **env):
    context = {k: v for k, v in os.environ.items() if not k.startswith(("ICON_", "REWRITE_", "VERIFY_"))}
    context.update(env)
    r = subprocess.run(args, env=context, capture_output=True)
    if (ok and r.returncode != 0) or (not ok and r.returncode == 0):
        raise AssertionError(f"退出码 {r.returncode}：{args}\n{r.stdout.decode(errors='replace')}\n{r.stderr.decode(errors='replace')}")
    return r


def digest_images(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).digest() for p in root.rglob("*.webp") if not p.name.startswith(".")}


def manifest(root, filename, title, rows):
    (root / filename).write_text(json.dumps({"name": title, "icons": [{"name": n, "url": u} for n, u in rows]}, ensure_ascii=False), encoding="utf-8")


def main():
    origin = Path(sys.argv[1])
    with tempfile.TemporaryDirectory(prefix="icon-proxy-rewrite-test.") as wd:
        root = Path(wd)
        shutil.copy2(origin / "Makefile", root / "Makefile")
        shutil.copytree(origin / "scripts", root / "scripts", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        dist = root / "dist"
        dist.mkdir()
        conf = root / "release.conf"
        common = dict(CONFIG=str(conf), TARGET=str(dist))

        def make(target, options, *, dry, ok=True):
            args = ["make", "--no-print-directory", "-C", str(root), "-f", "Makefile", target, *[f"{k}={v}" for k, v in common.items()], *[f"{k}={v}" for k, v in options.items()]]
            args.append("REWRITE_DRY_RUN=" + ("1" if dry else "0"))
            # 防止从调用环境意外取旧 URL/固定选项；仅显式传入本次测试的变量。
            r = call(args, ok=ok)
            if ok:
                print(r.stdout.decode(errors="replace"), end="")
            return r

        old_names = ("SetA", "Other セット", "Label#?%+")
        for label in old_names:
            for directory, nested in ((dist / label, False), (dist / label / "nested", True)):
                directory.mkdir(parents=True, exist_ok=True)
                filename = "Icon + #?%20 &.webp"
                (directory / filename).write_bytes((label + (" nested" if nested else "")).encode("utf-8"))
            prefix = f"https://old.example/r/old/prefix/{quote(label, safe='', encoding='utf-8')}/"
            suffix = quote("Icon + #?%20 &.webp")
            manifest(dist, f"pre-{label}.json", f"pre-{label}", [("Icon + #?%20 &.webp", prefix + suffix), ("Icon + #?%20 &.webp", prefix + "nested/" + suffix)])
        images = digest_images(dist)
        conf.write_text('ICON_BASE_URL="https://new.example/static"\nICONSET_DIR="files/v2"\nDIST_DIR="dist"\nPATH_SEGMENT_PREFIX="pre-"\n', encoding="utf-8")
        old_bytes = {p.name: p.read_bytes() for p in dist.glob("*.json")}
        options = dict(REWRITE_OLD_BASE_URL="https://old.example/r/old", REWRITE_OLD_ICONSET_DIR="prefix", REWRITE_BASE_URL="https://new.example/static", REWRITE_ICONSET_DIR="files/v2")
        make("rewrite-json", options, dry=True)
        assert {p.name: p.read_bytes() for p in dist.glob("*.json")} == old_bytes
        make("rewrite-json", options, dry=False)
        assert digest_images(dist) == images
        assert len(list(dist.glob("*.json"))) == 3
        for label in old_names:
            title = "pre-" + label
            path = next(p for p in dist.glob("*.json") if json.loads(p.read_text())["name"] == title)
            doc = json.loads(path.read_text(encoding="utf-8"))
            assert doc["name"] == title
            rows = sorted(doc["icons"], key=lambda a: a["url"])
            expected_root = "https://new.example/static/files/v2/" + quote(label, safe='', encoding='utf-8') + "/"
            assert [r["url"] for r in rows] == [expected_root + "Icon%20%2B%20%23%3F%2520%20%26.webp", expected_root + "nested/Icon%20%2B%20%23%3F%2520%20%26.webp"], (title, rows)
        # 重跑不得再写或改名；接着兼容已把新值写入配置但运行了不生成新名称前缀的变更。
        before = {p.name: p.read_bytes() for p in dist.glob("*.json")}
        r = make("rewrite-json", {}, dry=True)
        assert "无需修改".encode() in r.stdout
        make("rewrite-json", {}, dry=False)
        assert {p.name: p.read_bytes() for p in dist.glob("*.json")} == before
        make("rewrite-json", dict(REWRITE_BASE_URL="https://cdn.example/dist", REWRITE_ICONSET_DIR="pics", REWRITE_RENAME_PREFIX="1", REWRITE_PREFIX="new-"), dry=False)
        assert digest_images(dist) == images
        assert len(list(dist.glob("*.json"))) == 3 and not list(dist.glob("pre-*.json"))
        rows = [r for p in dist.glob("*.json") for r in json.loads(p.read_text())["icons"]]
        assert len(rows) == 6
        assert all(r["url"].startswith("https://cdn.example/dist/pics/") for r in rows)
        assert all(".webp" in r["url"] and "%23%3F%2520" in r["url"] for r in rows)
        # 出错时不删除原有清单；错误选项和软链接均不通过。
        saved = {p.name: p.read_bytes() for p in dist.glob("*.json")}
        broken = dict(REWRITE_BASE_URL="https://other.example/z", REWRITE_ICONSET_DIR="other")
        (dist / "corrupt.json").write_text("{", encoding="utf-8")
        assert make("rewrite-json", broken, dry=False, ok=False).returncode != 0
        assert {p.name: p.read_bytes() for p in dist.glob("*.json") if p.name != "corrupt.json"} == saved
        (dist / "corrupt.json").unlink()
        symlink = dist / "link.json"
        symlink.symlink_to(root / "does-not-exist")
        assert make("rewrite-json", broken, dry=False, ok=False).returncode != 0
        assert symlink.is_symlink() and {p.name: p.read_bytes() for p in dist.glob("*.json") if p.name != "link.json"} == saved
    print("离线 JSON 验收通过：URL/父目录替换、名称前缀、Unicode/特殊字符和嵌套同 filename、只读预览、幂等、错误和软链接保护。")


if __name__ == "__main__":
    main()
