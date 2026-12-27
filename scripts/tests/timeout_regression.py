#!/usr/bin/env python3
"""隔离测试：超时即终止并报告、跳过损坏项、恢复后复用成功产物、改源拒绝旧缓存。"""
import os
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile


def command(args, env, ok=True):
    p = subprocess.run(args, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)

    if ok and p.returncode:
        raise AssertionError((p.returncode, p.stdout[-1200:], p.stderr[-800:]))
    if not ok and p.returncode == 0:
        raise AssertionError(('必须失败', p.stdout[-1200:], p.stderr[-800:]))
    return p


def main():
    root = Path(tempfile.mkdtemp(prefix='icon-safe-resume-'))
    try:
        proj, src, out = root/'project', root/'source'/'set', root/'out'
        proj.mkdir(); src.mkdir(parents=True); (proj/'web'/'test').mkdir(parents=True); (proj/'web'/'mirror'/'extra').mkdir(parents=True); (proj/'web'/'mirror'/'extra'/'keep.txt').write_text('keep'); out.mkdir()
        shutil.copytree(Path(__file__).resolve().parent.parent, proj/'scripts', ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        conf = root/'conf.sh'
        conf.write_text('ICON_BASE_URL="https://example.test"\nICON_CHANNEL_test_BASE_URL="https://example.test"\nICON_CHANNEL_mirror_BASE_URL="https://mirror.test/cdn"\nJSON_DIR="test"\nWEBP_LOSSLESS=1\nALLOW_ICO=1\n')
        rsvg = shutil.which('rsvg-convert')
        wrapper = root/'rsvg-convert'
        svg = '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12"><rect width="12" height="12" fill="blue"/></svg>'
        (src/'fast.svg').write_text(svg); (src/'slow.svg').write_text(svg); (out/'old.txt').write_text('keep')
        env = {k: v for k, v in os.environ.items() if not k.startswith(('ICON_PROXY_', 'VERIFY_'))}
        env.update(PATH=str(root)+os.pathsep+env['PATH'], RENDER_TIMEOUT='1', WORKERS='2', WEBP_QUALITY='90', WEBP_METHOD='4', WEBP_LOSSLESS='1')
        args = ['bash',str(proj/'scripts/build.sh'),'--source',str(root/'source'),'--target',str(out),'--config',str(conf),'--render-timeout','1','--failure-report',str(root/'failed.tsv')]
        # 用外部 POSIX 脚本证实渲染器超时生效，真实 rsvg 只用于后续成功/缓存对照。
        wrapper.write_text(f'#!/bin/sh\ncase "$*" in *slow.svg) exec sleep 9 ;; esac\nexec "{rsvg}" "$@"\n')
        wrapper.chmod(0o755)
        p = command(args, env, ok=False)
        report = (root/'failed.tsv').read_text()
        assert 'slow.svg' in report and '超过 1 秒' in report, (p.stderr, report)
        assert 'fast.svg' not in report, report
        assert (out/'old.txt').read_text() == 'keep' and not list(out.rglob('*.webp')) and not list((proj/'web'/'test').glob('*.json'))
        cached = proj/'.icon-proxy-build/stage/set/fast.webp'
        assert cached.is_file(); before = cached.stat().st_mtime_ns
        # 同一显式报告路径已保留供排查，处理好失败项后可清理再续跑。
        wrapper.write_text('#!/bin/sh\nexec sleep 9\n')
        retry = command(args, env, ok=False)
        assert '失败报告路径已存在' in retry.stderr and (out/'old.txt').exists(), retry.stderr
        wrapper.write_text(f'#!/bin/sh\nexec "{rsvg}" "$@"\n')
        (root/'failed.tsv').unlink()
        command(args, env)
        assert not (root/'failed.tsv').exists() and not (out/'old.txt').exists()
        assert cached.stat().st_mtime_ns == before, '已校验的 fast.webp 应复用，不再次渲染'
        assert sorted(item.name for item in out.rglob('*.webp')) == ['fast.webp', 'slow.webp']
        assert not list(out.glob('*.json')) and (proj/'web'/'test'/'set.json').is_file()
        published = json.loads((proj/'web'/'test'/'set.json').read_text(encoding='utf-8'))
        assert published == {'name': 'set', 'icons': [{'name': name, 'url': f'https://example.test/set/{name}'} for name in ('fast.webp', 'slow.webp')]}, published
        assert not (proj/'web'/'mirror'/'set.json').exists(), '未指定 --channel 时不应写出可选渠道'
        if (root/'failed.tsv').exists():
            (root/'failed.tsv').unlink()
        args.append('--channel')
        args.append('mirror')
        command(args, env)
        mirrored = json.loads((proj/'web'/'mirror'/'set.json').read_text(encoding='utf-8'))
        assert mirrored['name'] == 'set' and sorted((x['name'], x['url']) for x in mirrored['icons']) == sorted((x['name'], x['url'].replace('https://example.test/', 'https://mirror.test/cdn/')) for x in published['icons']), mirrored
        assert (proj/'web'/'mirror'/'extra'/'keep.txt').read_text() == 'keep' and (proj/'web'/'test'/'set.json').is_file()
        print('超时、失败报告及成功后重试发布：通过')
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main())
