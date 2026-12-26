#!/usr/bin/env python3
"""读取上游只读；按目标名归组，并生成逐张转换清单。"""
from collections import defaultdict
import argparse
import json
import os
from pathlib import Path
import sys
from urllib.parse import quote

SUPPORTED = {'.png', '.jpg', '.jpeg', '.jpe', '.gif', '.webp', '.svg', '.svgz', '.ico', '.cur', '.tif', '.tiff', '.bmp', '.dib', '.avif', '.heic', '.heif'}


def inventory(source, work):
    source = source.resolve(strict=True)
    work = work.resolve(strict=True)
    stem_groups = defaultdict(list)
    for directory, dirs, files in os.walk(source, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
        for d in dirs:
            p = Path(directory) / d
            if p.is_symlink():
                raise ValueError(f'源目录内的链接不受支持：{p.relative_to(source)}')
        for name in sorted(files):
            if name.startswith('.'):
                continue
            p = Path(directory) / name
            if p.is_symlink() or not p.is_file():
                raise ValueError(f'不支持的源文件或链接：{p.relative_to(source)}')
            if '.' not in name or p.suffix.lower() not in SUPPORTED:
                raise ValueError(f'不支持的图片或包含非图片文件：{p.relative_to(source)}')
            if p.suffix.lower() == '.cur':
                raise ValueError(f'不支持将 Windows 光标转换为静态图标：{p.relative_to(source)}')
            rel = p.relative_to(source).as_posix()
            stem_groups[rel[:-len(p.suffix)]].append((rel, p, p.suffix[1:].lower()))
    # APFS 默认大小写不敏感，不同大小写文件名也不能共享同一个输出目录项。
    unique_targets = {}
    groups_casefold = defaultdict(list)
    for key in stem_groups:
        groups_casefold[key.casefold()].append(key)
    for folded, keys in groups_casefold.items():
        if len(keys) == 1:
            key = keys[0]
            for idx, path in enumerate(sorted(stem_groups[key]), 1):
                suffix = f'.variant-{idx}' if idx > 1 else ''
                unique_targets[key + suffix] = [(*path, key)]
            continue
        for key in sorted(keys):
            directory, _, _ = key.rpartition('/')
            directory = directory + '/' if directory else ''
            for idx, path in enumerate(sorted(stem_groups[key]), 1):
                # 加原文件名的十六进制校验码，不依靠仅大小写不同的目标名。
                code=key.rsplit('/',1)[-1].encode('utf-8','surrogateescape').hex()[-8:]
                unique_targets[f'{directory}{path[1].name}.by-case-{code}-{idx}']=[(*path, key)]
    # 将去重后的 stem 与原始 stem 分开：保留真实源路径用于转换，差异只在目标文件名。
    renamed=defaultdict(list)
    for key,items in unique_targets.items():
        for item in items:
            if len(item)==4:
                rel,path,ext,original=item
                renamed[key].append((rel,path,ext,original))
            else:renamed[key].append((*item,key))
    assert sum(map(len, renamed.values())) == sum(map(len, stem_groups.values())), (sum(map(len,renamed.values())),sum(map(len,stem_groups.values())))
    stem_groups = renamed
    if not stem_groups:
        raise ValueError(f'没有可转换的图片：{source}')
    groups = []
    for stem, sources in sorted(stem_groups.items()):
        # 每项源已在大小写不敏感的目标空间内得到唯一名称。
        parent, leaf = stem.rsplit('/', 1) if '/' in stem else ('.', stem)
        for index, (rel, src, ext, original) in enumerate(sources):
            target = stem + '.webp'
            groups.append({'stem': original, 'target': target, 'parents': parent, 'leaf': leaf + '.webp', 'order': index,
                           'source': {'relative': rel, 'format': ext, 'bytes': src.stat().st_size},
                           'url': None, 'output': None, 'state': 'pending', 'manifest': None})
    if len({group['target'].casefold() for group in groups}) != len(groups):
        raise ValueError('目标路径在大小写折叠后仍不唯一')
    work.mkdir(parents=True, exist_ok=True)
    (work / 'images.json').write_text(json.dumps(groups, ensure_ascii=False, indent=2), encoding='utf-8')
    (work / 'inventory-count').write_text(str(len(groups)), encoding='ascii')
    count_groups = sum(len(keys) > 1 for keys in groups_casefold.values())
    print(f'源文件 {len(groups)} 张，将生成 {len(groups)} 个 WebP；同名或仅大小写不同（{count_groups} 组）已保存为互不覆盖的独立目标。')
    return groups


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('work', type=Path)
    args = parser.parse_args()
    try:
        inventory(args.source, args.work)
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
