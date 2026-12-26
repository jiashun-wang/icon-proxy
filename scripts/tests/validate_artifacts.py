"""小规模独立验收：用已知期望值检查现有构建和验收入口，不参与构建。"""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile


def run(*args, env=None, ok=True):
    r = subprocess.run(args, env=env, capture_output=True)
    if ok and r.returncode:
        raise AssertionError(f"{args} failed {r.returncode}:\n{r.stdout.decode(errors='replace')}\n{r.stderr.decode(errors='replace')}")
    return r


def snapshot(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def main():
    source_root = Path(sys.argv[1]).resolve()
    conf = 'ICON_BASE_URL="https://example.com/base"\nDIST_DIR="dist"\nPATH_SEGMENT_PREFIX="pre-"\nWEBP_LOSSLESS=1\nALLOW_ICO=1\n'
    with tempfile.TemporaryDirectory(prefix='icon-proxy-artifact-check.') as wd:
        root = Path(wd)
        proj = root / 'project'
        origin = root / 'origin'
        dist = root / 'build'
        shutil.copytree(source_root / 'scripts', proj / 'scripts', ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        (proj / 'scripts' / 'config.sh').write_text(conf)
        (origin / '标签 集').mkdir(parents=True)
        (origin / '独立' / 'nested').mkdir(parents=True)
        (origin / '标签 集' / 'nested').mkdir(parents=True)
        run('magick', '-size', '8x8', 'xc:none', 'PNG32:' + str(origin / '标签 集' / '图标+ A.png'))
        run('magick', '-size', '6x4', 'xc:#675bdf', 'PNG32:' + str(origin / '标签 集' / 'nested' / '图标+ A.png'))
        run('magick', '-size', '9x9', 'xc:#08a99b', 'PNG24:' + str(origin / '独立' / 'sample.png'))
        run('magick', '-size', '5x5', 'xc:#e4a744', 'PNG24:' + str(origin / '根图标.png'))
        before = snapshot(origin)
        def build(extra=None, target=dist, environment=None):
            return run('bash', str(proj / 'scripts' / 'build.sh'), '--source', str(origin), '--target', str(target), *(extra or []), env=environment)
        def verify(extra=None, target=dist, environment=None, ok=True):
            return run('bash', str(proj / 'scripts' / 'verify.sh'), '--target', str(target), *(extra or []), env=environment, ok=ok)
        build()
        assert snapshot(origin) == before
        assert sorted(p.relative_to(dist).as_posix() for p in dist.rglob('*.webp')) == sorted(['根图标.webp', '独立/sample.webp', '标签 集/nested/图标+ A.webp', '标签 集/图标+ A.webp']), sorted(p.relative_to(dist).as_posix() for p in dist.rglob('*.webp'))
        assert sorted(p.name for p in dist.glob('*.json')) == sorted(['dist.json', '标签 集.json', '独立.json']), sorted(p.name for p in dist.glob('*.json'))
        parent_json = json.loads((dist / '标签 集.json').read_text())
        other_json = json.loads((dist / '独立.json').read_text())
        root_json = json.loads((dist / 'dist.json').read_text())
        assert root_json == {'name': 'pre-', 'icons': [{'name': '根图标.webp', 'url': 'https://example.com/base/%E6%A0%B9%E5%9B%BE%E6%A0%87.webp'}]}, root_json
        assert parent_json['name'] == 'pre-标签 集'
        assert other_json['name'] == 'pre-独立'
        assert sorted(e['name'] for e in parent_json['icons']) == ['图标+ A.webp', '图标+ A.webp']
        urls = sorted(e['url'] for e in parent_json['icons'])
        assert urls == sorted(['https://example.com/base/%E6%A0%87%E7%AD%BE%20%E9%9B%86/%E5%9B%BE%E6%A0%87+%20A.webp', 'https://example.com/base/%E6%A0%87%E7%AD%BE%20%E9%9B%86/nested/%E5%9B%BE%E6%A0%87+%20A.webp']), urls
        assert [e['name'] for e in other_json['icons']] == ['sample.webp']
        verify(environment={**os.environ, 'VERIFY_SOURCE': str(origin), 'VERIFY_PIXELS': '1'})
        # 无源图也可以校验文件与 URL 映射。
        verify(environment={k: v for k, v in os.environ.items() if not k.startswith('ICON_PROXY_')})
        # 独立运行时的源路径、目标路径不能从调用者环境泄漏；每次均用显式 CLI 或 VERIFY_SOURCE。
        assert not any(k.startswith('ICON_PROXY_') for k in os.environ), '请勿在测试进程导出 ICON_PROXY_ 路径'
        old = snapshot(dist)
        # 目标损坏的 WebP、缺少 URL 条目、篡改 URL 均会导致只读校验失败。
        for kind in ('unknown_url', 'empty_json', 'no_entry', 'odd_webp'):
            broken = root / ('bad-' + kind)
            shutil.copytree(dist, broken)
            p = broken / '标签 集.json'
            if kind == 'unknown_url':
                j = json.loads(p.read_bytes()); j['icons'][0]['url'] = 'https://example.com/base/missing.webp'; p.write_text(json.dumps(j, ensure_ascii=False))
            elif kind == 'empty_json':
                j = json.loads(p.read_bytes()); j['icons'] = []; p.write_text(json.dumps(j, ensure_ascii=False))
            elif kind == 'no_entry':
                (broken / '标签 集' / 'nested' / '图标+ A.webp').unlink()
            elif kind == 'odd_webp':
                (broken / '独立' / 'sample.webp').write_bytes(b'RIFF' + b'not a webp payload')
            assert verify(target=broken, ok=False).returncode != 0
        # 再次成功构建会清理临时目录，不影响上游或成品内容。
        build()
        assert snapshot(origin) == before and snapshot(dist) == old
        assert not list(root.glob('.icon-proxy-*'))
        # 已有一个分发目录时可完整换入，替换后旧版占位也清理。
        verify(environment={**os.environ, 'VERIFY_SOURCE': str(origin), 'VERIFY_PIXELS': '1'})
    print('独立产物验收通过：中文/空格、嵌套图标集按文件夹自动生成中文名 JSON、无额外 URL 目录、清单空值和损坏文件拒绝、重复构建、回滚清理。')


if __name__ == '__main__':
    main()
