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
        # 这是旧版编码清单名的测试；现在的普通配置不包含 ICONSET_DIR，因此从旧名迁走要显式指定前缀。
        conf.write_text('ICON_BASE_URL="https://new.example/static"\nDIST_DIR="dist"\nPATH_SEGMENT_PREFIX="pre-"\n', encoding="utf-8")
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
            expected_root = "https://new.example/static/files/v2/" + quote(label, safe='._+-!~()*,:@;$&', encoding='utf-8') + "/"
            assert [r["url"] for r in rows] == [expected_root + "Icon%20+%20%23%3F%2520%20&.webp", expected_root + "nested/Icon%20+%20%23%3F%2520%20&.webp"], (title, rows)
        # 显式移除前缀时，继续信任已提供的旧 URL/目录映射；自动发现仅可用于当前原名 JSON。
        # 重跑不得再写或改名。
        before = {p.name: p.read_bytes() for p in dist.glob("*.json")}
        # 当前目录名已还原为“原文件夹名+.json”时，无需旧 ICONSET_DIR 也能迁移。
        # 同时使用配置中的「不设 ICONSET_DIR」方式。
        r = make("rewrite-json", {"REWRITE_OLD_BASE_URL": "https://new.example/static", "REWRITE_OLD_ICONSET_DIR": "files/v2"}, dry=True)
        assert "无需修改".encode() in r.stdout, r.stderr
        assert "无需修改".encode() in r.stdout
        make("rewrite-json", {"REWRITE_OLD_BASE_URL": "https://new.example/static", "REWRITE_OLD_ICONSET_DIR": "files/v2"}, dry=False)
        assert {p.name: p.read_bytes() for p in dist.glob("*.json")} == before
        make("rewrite-json", dict(REWRITE_BASE_URL="https://cdn.example/dist", REWRITE_OLD_BASE_URL="https://new.example/static", REWRITE_OLD_ICONSET_DIR="files/v2", REWRITE_ICONSET_DIR="pics", REWRITE_RENAME_PREFIX="1", REWRITE_PREFIX="new-"), dry=False)
        assert digest_images(dist) == images
        assert len(list(dist.glob("*.json"))) == 3 and not list(dist.glob("pre-*.json"))
        rows = [r for p in dist.glob("*.json") for r in json.loads(p.read_text())["icons"]]
        assert len(rows) == 6
        assert all(r["url"].startswith("https://cdn.example/dist/pics/") for r in rows)
        assert all(".webp" in r["url"] and "%23%3F%2520" in r["url"] and "+" in r["url"] and "&" in r["url"] for r in rows)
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
    # 不设置 ICONSET_DIR 时自动保留实际目录命名的 JSON；显式映射仍可改 URL 公共目录。
    with tempfile.TemporaryDirectory(prefix="icon-proxy-rewrite-default.") as wd:
        root = Path(wd)
        shutil.copy2(origin / "Makefile", root / "Makefile")
        shutil.copytree(origin / "scripts", root / "scripts", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        dist = root / "dist"
        for folder, name in (("材质", "a.webp"), ("资源 包", "b.webp")):
            (dist / folder).mkdir(parents=True)
            (dist / folder / name).write_bytes(folder.encode("utf-8"))
            manifest(dist, folder + ".json", folder, [(name, f"https://assets.example.test/Api/root/{quote(folder)}/{name}")])
        (root / "release.conf").write_text('ICON_BASE_URL="https://assets.example.test/Api/root"\n')
        call(["make", "--no-print-directory", "-C", str(root), "-f", "Makefile", "rewrite-json", f"CONFIG={root / 'release.conf'}", f"TARGET={dist}", "REWRITE_DRY_RUN=1"])
        options = [f"CONFIG={root / 'release.conf'}", f"TARGET={dist}", "REWRITE_OLD_ICONSET_DIR=.", "REWRITE_ICONSET_DIR=public/icons", "REWRITE_BASE_URL=https://cdn.example.test/Api", "REWRITE_DRY_RUN=0"]
        call(["make", "--no-print-directory", "-C", str(root), "-f", "Makefile", "rewrite-json", *options])
        assert sorted(p.name for p in dist.glob("*.json")) == ["材质.json", "资源 包.json"]
        for folder, name in (("材质", "a.webp"), ("资源 包", "b.webp")):
            rows = json.loads((dist / (folder + ".json")).read_text())
            assert rows["name"] == folder and rows["icons"] == [{"name": name, "url": f"https://cdn.example.test/Api/public/icons/{quote(folder)}/{name}"}]
            assert (dist / folder / name).is_file()
    # 真实发生的情况：现有 JSON 仍是旧 URL，但配置已先改成了新发布地址。
    with tempfile.TemporaryDirectory(prefix="icon-proxy-rewrite-prefix-change.") as wd:
        root = Path(wd)
        shutil.copy2(origin / "Makefile", root / "Makefile")
        shutil.copytree(origin / "scripts", root / "scripts", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        dist = root / "dist"
        for folder, name in (("素材", "图标 A.webp"), ("中文集", "b.webp")):
            (dist / folder).mkdir(parents=True)
            (dist / folder / name).write_bytes(folder.encode("utf-8"))
        old_url = "https://old.example.test/repo/root/"
        conf = root / "release.conf"
        conf.write_text('ICON_BASE_URL="https://new.example.test/repo/main/dist"\n')
        manifest(dist, "iconset-Favicon.json", "素材", [("图标 A.webp", old_url + quote("素材") + "/" + quote("图标 A.webp"))])
        manifest(dist, "中文集.json", "中文集", [("b.webp", old_url + quote("中文集") + "/b.webp")])
        original = {p.name: p.read_bytes() for p in dist.glob("*.json")}
        common = [f"CONFIG={conf}", f"TARGET={dist}"]
        preview = call(["make", "--no-print-directory", "-C", str(root), "-f", "Makefile", "rewrite-json", *common])
        assert "将更新 2 份 JSON" in preview.stdout.decode()
        assert {p.name: p.read_bytes() for p in dist.glob("*.json")} == original
        call(["make", "--no-print-directory", "-C", str(root), "-f", "Makefile", "rewrite-json", *common, "REWRITE_DRY_RUN=0"])
        assert sorted(p.name for p in dist.glob("*.json")) == sorted(["素材.json", "中文集.json"])
        for folder, name, title in (("素材", "图标 A.webp", "素材"), ("中文集", "b.webp", "中文集")):
            doc = json.loads((dist / (folder + ".json")).read_text())
            assert doc == {"name": title, "icons": [{"name": name, "url": "https://new.example.test/repo/main/dist/" + quote(folder) + "/" + quote(name)}]}, doc
        assert {p.relative_to(dist).as_posix() for p in dist.rglob("*.webp")} == {"素材/图标 A.webp", "中文集/b.webp"}
        assert digest_images(dist) == {'素材/图标 A.webp': hashlib.sha256("素材".encode()).digest(), '中文集/b.webp': hashlib.sha256("中文集".encode()).digest()}
        assert "无需修改" in call(["make", "--no-print-directory", "-C", str(root), "-f", "Makefile", "rewrite-json", *common]).stdout.decode()
    print("离线 JSON 验收通过：URL/父目录替换、旧前缀自动发现、名称前缀、Unicode/特殊字符和嵌套同 filename、只读预览、幂等、错误和软链接保护。")


if __name__ == "__main__":
    main()
