#!/usr/bin/env python3
"""SVG 矢量渲染尺寸：优先读取真实画布，必要时读取原生 PNG 头。"""
from argparse import ArgumentParser
import re
import subprocess
import sys

NUMBER = r'(\d+(?:\.\d+)?|\.\d+)'
LENGTH = re.compile(NUMBER + r'(px|pt)?')
ATTR = re.compile(r'''\s*(width|height)\s*=\s*(?:"([^"]*)"|'([^']*)')''')


def root_bounds(data, start=0):
    """得到根开始标签的起点与右角标；跳过 XML 声明、注释与 DOCTYPE。"""
    i = start
    while i < len(data):
        if data[i] != '<':
            return None
        if data.startswith(b'<!--', i):
            i += 4
            end = data.find(b'-->', i)
            if end < 0:
                return None
            i = end + 3
        elif data.startswith(b'<?', i):
            i += 2
            end = data.find(b'?>', i)
            if end < 0:
                return None
            i = end + 2
        elif data.startswith(b'<!DOCTYPE', i):
            i += 2
            depth = 0
            while i < len(data):
                c = data[i:i+1]
                if c in (b'"', b"'"):
                    close = data.find(c, i + 1)
                    if close < 0:
                        return None
                    i = close + 1
                    continue
                if c == b'[':
                    depth += 1
                elif c == b']':
                    depth = max(0, depth - 1)
                elif c == b'>' and depth == 0:
                    i += 1
                    break
                i += 1
            else:
                return None
        else:
            break
    m = re.match(rb'<([A-Za-z_:.-][\w:.-]*)(?=[\s/>])', data[i:])
    if not m or m[1].decode('ascii').split(':')[-1] != 'svg':
        return None
    j = i + m.end()
    while j < len(data):
        c = data[j:j+1]
        if c in (b'"', b"'"):
            end = data.find(c, j + 1)
            if end < 0:
                return None
            j = end + 1
        elif c == b'>':
            return i, j + 1
        else:
            j += 1
    return None


def declared(data):
    if not data:
        return None
    bounds = root_bounds(data)
    if not bounds:
        return None
    frag = data[bounds[0]:bounds[1]].decode('utf-8', errors='replace')
    result = {}
    for match in ATTR.finditer(frag, 1):
        if match[1] in result:
            continue
        value = match[2] if match[2] is not None else match[3]
        m = LENGTH.fullmatch(value.strip())
        if not m:
            return None
        number = float(m[1])
        if m.group(2) == 'pt':
            number *= 96 / 72
        result[match[1]] = number
    w, h = result.get('width'), result.get('height')
    return (w, h) if w and h and w > 0 and h > 0 and w < float('inf') and h < float('inf') else None


def scale_for(w, h, min_side, max_side=0):
    if w <= 0 or h <= 0 or min_side < 0 or max_side < 0:
        raise ValueError('SVG 渲染尺寸和上限必须为非负数')
    scale = max(1.0, min_side / max(w, h)) if min_side else 1.0
    if max_side:
        scale = min(scale, max_side / max(w, h))
    return scale


def native_size(svg):
    native = declared(svg)
    if native is not None:
        return native
    with subprocess.Popen(['rsvg-convert', '--format', 'png'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        data, _ = process.communicate(svg, timeout=30)
    if process.returncode or len(data) < 24 or data[:8] != b'\x89PNG\r\n\x1a\n' or data[12:16] != b'IHDR':
        raise ValueError('无法取得 SVG 原生画布（原生 PNG 渲染失败）')
    w, h = int.from_bytes(data[16:20], 'big'), int.from_bytes(data[20:24], 'big')
    if not w or not h:
        raise ValueError('SVG 原生 PNG 画布尺寸无效')
    return w, h


def render_dimensions(width, height, scale):
    """显式输出画布尺寸，至少一像素；由渲染器等比例适配到原生画布。"""
    return max(1, round(width * scale)), max(1, round(height * scale))


def sized_zoom(svg, min_side, max_side=0):
    w, h = native_size(svg)
    scale = scale_for(w, h, min_side, max_side)
    if scale == 1.0:
        return scale
    # 显式输出宽高覆盖 --zoom 的取整行为，尤其 em 与小数 viewBox 的样例。
    return render_dimensions(w, h, scale)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('svg')
    parser.add_argument('--min-side', type=int, default=512)
    parser.add_argument('--max-side', type=int, default=0)
    args = parser.parse_args()
    try:
        with open(args.svg, 'rb') as f:
            scale = sized_zoom(f.read(), args.min_side, args.max_side)
        width, height = scale if isinstance(scale, tuple) else (0, 0)
        if width and height:
            print('--width', width, '--height', height)
        else:
            print('--zoom', format(scale, '.9g'))
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f'错误：{exc}\n')


if __name__ == '__main__':
    main()
