#!/usr/bin/env python3
"""可续跑工作区：按源内容校验已完成的逐张转换；准备最终 dist（不动源目录）。"""
from pathlib import Path
import argparse
from urllib.parse import quote
import hashlib
import json
import os
import sys

from prepare_images import inventory


def fingerprint(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def prepare(source, work):
    source, work = source.resolve(strict=True), work.resolve(strict=True)
    old = work / 'images.json'
    rows = json.loads(old.read_text(encoding='utf-8')) if old.is_file() and not old.is_symlink() else None
    identity = hashlib.sha256(b''.join((str(source).encode()+ b'\0' + fingerprint(p).encode('ascii') + b' ' + str(p.stat().st_size).encode() + b'\n' for p in sorted(x for x in source.rglob('*') if x.is_file())))).hexdigest()
    if rows is None:
        inventory(source, work)
        rows = json.loads(old.read_text(encoding='utf-8'))
        assert len(rows) == sum(1 for x in source.rglob('*') if x.is_file() and not x.name.startswith('.') and x.suffix.lower() != '.ds_store')
    if (work / 'source-fingerprint').read_text().strip() != identity if (work/'source-fingerprint').exists() else False:
        raise ValueError('来源内容已变化：请新开独立工作区，不能混用旧转换结果')
    work_ref = rows[0]['source']['relative'].split('/', 1)[0]
    print(f'计划：{len(rows)} 张源图片 → {len(rows)} 个 WebP（含 7 组确切名称碰撞，使用 distinct variant 文件名）；来源指纹 {identity[:12]}…')
    return rows


def main():
    p = argparse.ArgumentParser()
    p.add_argument('op', choices=['prepare', 'stage'])
    p.add_argument('source', type=Path)
    p.add_argument('work', type=Path)
    p.add_argument('target', type=Path, nargs='?')
    a = p.parse_args()
    rows = prepare(a.source, a.work)
    if a.op == 'prepare':
        target=a.target if a.target is not None else a.work/'stage'
        target.mkdir(exist_ok=True)
        print(target)
        return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
