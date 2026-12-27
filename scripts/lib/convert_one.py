#!/usr/bin/env python3
"""单图转换：用内容解析出 PNG，再编码为 WebP；不修改上游源目录。"""
import ctypes
import os
from pathlib import Path
import signal
import subprocess
import sys


def terminate(p):
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        p.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()


def run(args, seconds, detail, env=None):
    with open(detail, 'wb') as err:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, env=env, start_new_session=True)
        try:
            status = process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            terminate(process)
            raise ValueError(f'超过 {seconds:g} 秒，已终止：{args[0]}')
        except BaseException:
            terminate(process)
            raise
    if status:
        message = Path(detail).read_text(encoding='utf-8', errors='replace').strip()
        raise ValueError(f'{args[0]} 退出 {status}：{message[:350]}')


def render(source, decoded, seconds, detail, max_side=0, svg_min_size=0):
    with source.open('rb') as f:
        sample = f.read(1024)
    kind = 'svg' if source.suffix.lower() in ('.svg', '.svgz') and b'<' in sample else ('ico' if source.suffix.lower() == '.ico' else 'raster')
    if kind == 'ico':
        allow = os.environ.get('ALLOW_ICO', '0') == '1'
        if not allow:
            raise ValueError('多尺寸 ICO 需要允许仅导出静态最大层（ALLOW_ICO=1）')
        # 无静态许可不得读层；许可后自动选择像素面积最大、同大小取最大色深的一层。
        details = subprocess.run(['magick', 'identify', '-quiet', '-format', '%w %h %z\n', str(source)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=seconds)
        layers = [tuple(map(int, line.split())) for line in details.stdout.splitlines() if line.strip()]
        if details.returncode or not layers:
            raise ValueError(f'ICO 层发现失败：{details.stderr[:200]}')
        index = max(range(len(layers)), key=lambda n: (layers[n][0]*layers[n][1], layers[n][2]))
        args = ['magick', '-limit', 'thread', '2', '-limit', 'map', '512MiB', str(source)+f'[{index}]', '-background', 'none', '-alpha', 'on', '-strip', 'PNG32:'+str(decoded)]
    elif kind == 'svg':
        args = ['rsvg-convert', '--keep-image-data']
        if max_side:
            args += ['--width', str(max_side), '--height', str(max_side)]
        elif svg_min_size:
            scale = subprocess.run([
                sys.executable, str(Path(__file__).with_name('svg_target.py')), str(source),
                '--min-side', str(svg_min_size),
            ], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=seconds)
            if scale.returncode:
                raise ValueError(scale.stderr.strip() or '无法计算 SVG 渲染比例')
            args += scale.stdout.split()
        args += ['--format', 'png', '--output', str(decoded), '--', str(source)]
    else:
        args = ['magick', '-limit', 'thread', '2', '-limit', 'map', '512MiB',
                '-define', 'png:exclude-chunks=date,time', str(source),
                '-background', 'none', '-alpha', 'on', '-strip']
        if max_side:
            args += ['-resize', f'{max_side}x{max_side}>']
        args += ['PNG32:' + str(decoded)]
    decoded.unlink(missing_ok=True)
    run(args, seconds, detail)
    if not decoded.is_file():
        raise ValueError('渲染没有生成 PNG 文件')
    run(['magick', 'identify', '-quiet', '-format', '%m %w %h\\n', str(decoded)], seconds, detail)
    return kind


def main():
    source, scratch, seconds = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
    max_side = int(sys.argv[4])
    decode = scratch / 'decoded.png'
    encoded = scratch / 'encoded.webp'
    detail = scratch / 'detail.txt'
    args = ['cwebp', '-quiet', '-metadata', 'none', '-mt']
    if int(os.environ.get('WEBP_LOSSLESS', '0')):
        args += ['-lossless', '-z', '6', '-exact']
    else:
        args += ['-q', os.environ['WEBP_QUALITY'], '-m', os.environ['WEBP_METHOD'], '-alpha_q', '100', '-sharp_yuv']
    if max_side:
        args += ['-resize', str(max_side), str(max_side)]
    try:
        scratch.mkdir(parents=True, exist_ok=True)
        if not Path(detail).exists(): Path(detail).write_text('',encoding='utf-8')
        svg_min_size = int(os.environ.get('WEBP_SVG_MIN_SIZE', '512'))
        kind = render(source, decode, seconds, detail, max_side, svg_min_size)
        encoded.unlink(missing_ok=True)
        command = args + [str(decode), '-o', str(encoded)]
        run(command, max(10, seconds), detail, env=os.environ.copy())
        if not encoded.is_file() or encoded.stat().st_size < 16:
            raise ValueError('cwebp 未生成有效输出')
        run(['webpinfo', '-quiet', str(encoded)], max(10, seconds), detail)
    except (OSError, ValueError) as exc:
        print(f'{source.name}：{exc}', file=sys.stderr)
        try:
            decode.unlink(missing_ok=True); encoded.unlink(missing_ok=True)
        except OSError:
            pass
        return 1
    print(encoded)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
