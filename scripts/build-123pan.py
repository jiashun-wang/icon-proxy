#!/usr/bin/env python3
"""生成 123pan 清单或只读比较 dist；图片原样引用，不转换或上传。"""
from argparse import ArgumentParser
import io
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import sys
from tempfile import mkdtemp
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORKBOOK = ROOT / 'data' / '202612280416583381202.xlsx'
DEFAULT_TARGET = ROOT / 'web' / '123pan'
HEADERS = ('源名称', '文件夹', '文件大小', '文件链接')


def xml_part(names, archive, name, max_bytes, *, parse=True):
    if name not in names:
        raise ValueError(f'工作簿缺少 XML 部件：{name}')
    with archive.open(name) as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f'工作簿 XML 部件超过读取上限：{name}')
    upper = raw.upper()
    if b'<!DOCTYPE' in upper or b'<!ENTITY' in upper:
        raise ValueError(f'工作簿 XML 不应含 DTD 或实体声明：{name}')
    if not parse:
        return raw
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f'工作簿 XML 无法解析：{name}') from exc


def relationship_path(target, source):
    if not target or target.startswith(('/', '\\')) or '\\' in target or ':' in target.split('/', 1)[0]:
        raise ValueError(f'工作簿关系不能指向外部路径：{target!r}')
    path = posixpath.normpath(posixpath.join(posixpath.dirname(source), *target.split('/')))
    if path.startswith('../'):
        raise ValueError(f'工作簿关系目标越过包根：{target!r}')
    return path


def read_rows(workbook, sheet=None):
    # 数据大小/共享字符串数依赖实际工作簿；超限 ZIP 条目直接拒绝，避免解压截断或写入非预期内容。
    with ZipFile(workbook) as archive:
        infos = archive.infolist()
        if any(i.is_dir() for i in infos) or len(infos) > 256 or sum(i.file_size for i in infos) > 1024 * 1024 * 1024:
            raise ValueError('工作簿压缩包部件过多或解压大小过大')
        names = {i.filename for i in infos}
        pkg = xml_part(names, archive, '_rels/.rels', 2 * 1024 * 1024)
        rel_ns = pkg.tag[1:].split('}', 1)[0]
        if pkg.tag.split('}', 1)[1] != 'Relationships':
            raise ValueError('工作簿根关系格式不支持')
        book = None
        for rel in pkg:
            if rel.tag == f'{{{rel_ns}}}Relationship' and rel.attrib.get('Type', '').endswith('/officeDocument'):
                if book is not None:
                    raise ValueError('工作簿有多个主文档关系')
                book = relationship_path(rel.attrib.get('Target', '').lstrip('/'), '')
        if book is None or book not in names:
            raise ValueError('工作簿主文档关系缺失')
        rels_name = posixpath.join(posixpath.dirname(book), '_rels', posixpath.basename(book) + '.rels')
        rels = xml_part(names, archive, rels_name, 2 * 1024 * 1024)
        rns = rels.tag[1:].split('}', 1)[0]
        if rels.tag.split('}', 1)[1] != 'Relationships':
            raise ValueError('工作簿文档关系格式不支持')
        targets = {}
        for rel in rels:
            if rel.tag != f'{{{rns}}}Relationship':
                continue
            if rel.attrib.get('TargetMode') == 'External':
                continue
            key = rel.attrib.get('Id', '')
            if not key or key in targets:
                raise ValueError('工作簿关系 ID 缺失或重复')
            targets[key] = (rel.attrib.get('Type', ''), rel.attrib.get('Target', ''))
        doc = xml_part(names, archive, book, 2 * 1024 * 1024)
        ns = doc.tag[1:].split('}', 1)[0]
        if doc.tag.split('}', 1)[1] != 'workbook':
            raise ValueError('工作簿主文档格式不支持')
        sheets = doc.findall(f'{{{ns}}}sheets/{{{ns}}}sheet')
        if not sheets:
            raise ValueError('工作簿没有工作表')
        if sheet is None:
            view = doc.find(f'{{{ns}}}bookViews/{{{ns}}}workbookView')
            active = int(view.attrib.get('activeTab', 0)) if view is not None else 0
            if not 0 <= active < len(sheets):
                raise ValueError('工作簿活动工作表超出范围')
            selected = sheets[active]
            sheet = selected.attrib.get('name', f'Sheet{active + 1}')
        else:
            selected = next((x for x in sheets if x.attrib.get('name') == sheet), None)
        if selected is None or not sheet:
            raise ValueError(f'找不到工作表：{sheet!r}')
        rid = next((v for k, v in selected.attrib.items() if k.endswith('}id')), '')
        if rid not in targets:
            raise ValueError(f'找不到工作表关系：{sheet!r}')
        typ, sheet_target = targets[rid]
        if not typ.endswith('/worksheet'):
            raise ValueError(f'工作表的包关系不是 worksheet：{sheet!r}')
        ws = relationship_path(sheet_target, book)
        strings = []
        starget = next((relationship_path(t, book) for ty, t in targets.values() if ty.endswith('/sharedStrings')), None)
        if starget is not None:
            sdoc = xml_part(names, archive, starget, 64 * 1024 * 1024)
            sns = sdoc.tag[1:].split('}', 1)[0]
            if sns != ns or sdoc.tag.split('}', 1)[1] != 'sst':
                raise ValueError('共享字符串格式不支持')
            for entry in sdoc:
                if entry.tag == f'{{{sns}}}si':
                    chunks = []
                    for piece in entry:
                        if piece.tag == f'{{{sns}}}t':
                            chunks.append(piece.text or '')
                        elif piece.tag == f'{{{sns}}}r':
                            chunks.extend(t.text or '' for t in piece if t.tag == f'{{{sns}}}t')
                        else:
                            raise ValueError(f'共享字符串含不支持的内容：{piece.tag}')
                    strings.append(''.join(chunks))
        wdoc = xml_part(names, archive, ws, 32 * 1024 * 1024, parse=False)
        rows = []
        def iter_row_elements(xml):
            depth = 0
            for event, elem in ET.iterparse(io.BytesIO(xml), events=('start', 'end')):
                if elem.tag == f'{{{ns}}}row':
                    if event == 'start':
                        depth += 1
                        if depth != 1:
                            raise ValueError('工作表行结构无效')
                    else:
                        depth -= 1
                        yield elem
                        elem.clear()
                        if depth != 0:
                            raise ValueError('工作表行结构无效')
            if depth:
                raise ValueError('工作表 XML 未完成')
        for row in iter_row_elements(wdoc):
            number = row.attrib.get('r')
            if not number or not number.isdigit() or int(number) < 1:
                raise ValueError('工作表行号缺失或非法')
            row_no = int(number)
            if 'hidden' in row.attrib.get('hidden', '').lower() and row.attrib.get('hidden') not in {'0', 'false'}:
                rows.append((row_no, {}, sheet))
                continue
            cells = {}
            for cell in row:
                if cell.tag != f'{{{ns}}}c':
                    continue
                address = cell.attrib.get('r', '')
                match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]*)', address)
                if not match or int(match[2]) != row_no or int(match[2]) > 1048576:
                    raise ValueError(f'工作表单元格地址不合法：{address!r}')
                col = match[1]
                if col in cells:
                    raise ValueError(f'工作表同一行有重复单元格：{address}')
                typ = cell.attrib.get('t', 'n')
                value = cell.find(f'{{{ns}}}v')
                if typ == 's':
                    try:
                        text = strings[int(value.text)] if value is not None and value.text else None
                    except (ValueError, IndexError) as exc:
                        raise ValueError(f'共享字符串无效：{address}') from exc
                    if text is None:
                        raise ValueError(f'共享字符串单元格无索引：{address}')
                elif typ == 'inlineStr':
                    inline = cell.find(f'{{{ns}}}is')
                    text = ''.join(x.text or '' for x in inline.iter(f'{{{ns}}}t')) if inline is not None else ''
                elif typ in {'n', 'str'}:
                    text = (value.text or '') if value is not None else ''
                else:
                    raise ValueError(f'不支持的单元格类型 {typ!r}：{address}')
                cells[col] = text
            rows.append((row_no, cells, sheet))
        return rows


def validate_size(text):
    if text.isascii() and text.isdecimal():
        if int(text) > 0:
            return
    elif re.fullmatch(r'[1-9][0-9]*(?:\.0*[0-9]*)?(?:[Ee][+]?[0-9]+)?', text):
        return
    raise ValueError('文件大小应为正整数')


def validate_link(url):
    if not url or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise ValueError(f'文件链接含空白或控制符：{url!r}')
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ValueError(f'文件链接端口或地址无效：{url!r}') from exc
    if parts.scheme != 'https' or not parts.hostname or '@' in parts.netloc or parts.netloc.endswith(':') or (port is not None and not 0 < port < 65536):
        raise ValueError(f'文件链接应为不含凭据的 https URL：{url!r}')
    if parts.query or '?' in url or parts.fragment or '#' in url or any(ch in url for ch in '<>\\'):
        raise ValueError(f'文件链接不应包含查询、片段或控制语法的字符：{url!r}')
    segments = parts.path.split('/')[1:]
    if any(not segment or segment in {'.', '..'} or '\\' in segment for segment in segments):
        raise ValueError(f'文件链接路径不能包含空目录、.、.. 或反斜杠：{url!r}')
    final_segment = segments[-1]
    if len(final_segment) <= len('.webp') or not final_segment.lower().endswith('.webp') or final_segment in {'.webp', '..webp'}:
        raise ValueError(f'文件链接应指向有效的 .webp 文件：{url!r}')
    return url


def parse_records(rows):
    by_row = {row: cells for row, cells, _ in rows}
    if 1 not in by_row or [by_row[1].get(col, '') for col in 'ABCD'] != list(HEADERS):
        raise ValueError('表头 A1:D1 应为：源名称、文件夹、文件大小、文件链接')
    result = {}; count = 0; seen_links = set()
    for row_no in sorted(by_row):
        if row_no == 1:
            continue
        cells = by_row[row_no]
        if not any(cells.values()):
            continue
        if set(cells) - set('ABCD') or any(not cells.get(c) for c in 'ABCD'):
            raise ValueError(f'第 {row_no} 行应有 A:D 四个非空字段')
        name, folder, size, url = (cells[col] for col in 'ABCD')
        try:
            validate_size(size)
            parts = folder.split('/')
            if len(parts) < 3 or parts[0] or '\\' in folder or any(p in {'', '.', '..'} for p in parts[1:]):
                raise ValueError(f'文件夹应位于 /图标集/…/文件名.webp：{folder!r}')
            if any(ch in name for ch in ('/', '\\')) or name in {'.webp', '..webp'} or any(ord(ch) < 32 for ch in name):
                raise ValueError(f'源名称不安全：{name!r}')
            if not parts[-1].lower().endswith('.webp') or name != parts[-1]:
                raise ValueError(f'源名称与文件夹末尾的 WebP 文件名不一致：{name!r} / {folder!r}')
            validate_link(url)
        except ValueError as exc:
            raise ValueError(f'工作表 {row_no} 行：{exc}') from exc
        if url in seen_links:
            raise ValueError(f'第 {row_no} 行文件链接重复：{url}')
        seen_links.add(url)
        group_name = parts[1]
        group = result.setdefault(group_name, [])
        if any(name.casefold() == e['name'].casefold() for e in group):
            raise ValueError(f'第 {row_no} 行图标集 {group_name} 中名称重复或仅大小写不同：{name}')
        group.append({'name': name, 'url': url, 'source_path': folder})
        count += 1
    if not count:
        raise ValueError('工作簿没有可生成的 123pan 图标记录')
    return result, count


def dist_comparison(groups, dist):
    """只比较顶层分类中的 dist/*.webp 与工作簿 B 列的实际文件路径。"""
    dist = Path(dist)
    if not dist.is_dir():
        raise ValueError(f'dist 目录不存在或不是目录：{dist}')
    expected = {}
    for group, entries in groups.items():
        for entry in entries:
            # B 列形如 /图标集/.. /文件名.webp；123pan 上传路径不保留 dist/，不按 URL 反推。
            relative = entry['source_path'].lstrip('/')
            if not relative.endswith('.webp'):
                relative = relative.rsplit('.', 1)[0] + '.webp'
            expected[relative] = entry['name']
    missing = {}
    present = set()
    dist_total = 0
    for directory in sorted(dist.iterdir(), key=lambda p: p.name):
        if directory.name.startswith('.') or directory.is_symlink() or not directory.is_dir():
            continue
        files = sorted((p for p in directory.iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower() == '.webp'), key=lambda p: p.name)
        if not files:
            continue
        dist_total += len(files)
        absent = [file.name for file in files if f'{directory.name}/{file.name}' not in expected]
        if absent:
            missing[directory.name] = absent
        present.update(f'{directory.name}/{file.name}' for file in files)
    for directory in expected:
        if '/' not in directory:
            raise ValueError(f'工作簿不含 /图标集/…/文件名.webp 的完整相对路径：{directory}（无法与不带 dist/ 的 123pan 上传路径比对）')
    extra_workbook = sorted(relative for relative in expected if relative not in present)
    return missing, extra_workbook, dist_total


def show_dist_comparison(groups, dist):
    missing, extra, dist_total = dist_comparison(groups, dist)
    xlsx_total = sum(len(entries) for entries in groups.values())
    out = [f'对比 {dist}：dist 顶层分类中有 {dist_total} 个 WebP，工作簿有 {xlsx_total} 条。']
    if not missing:
        out.append('缺失：无（检查到的 dist 顶层分类 WebP 都在工作簿中）。')
    else:
        out.append(f'缺失：{len(missing)} 个图标集，共 {sum(map(len, missing.values()))} 个 WebP。')
        for folder, names in missing.items():
            out.append(f'{folder}（缺 {len(names)} 个）：')
            out.extend('  ' + name for name in names)
    if extra:
        out.append(f'工作簿另有 {len(extra)} 条 dist 中不存在（或不在顶层分类中）的记录。')
    print('\n'.join(out), flush=True)
    return 1 if missing else 0


def group_output(folder, entries, prefix=''):
    return {'name': prefix + folder, 'icons': sorted(({'name': e['name'], 'url': e['url']} for e in entries), key=lambda e: (e['name'], e['url']))}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--workbook', type=Path, default=DEFAULT_WORKBOOK)
    parser.add_argument('--target', type=Path, default=DEFAULT_TARGET)
    parser.add_argument('--source', type=Path, help='可选的 icon/渠道对应图集目录，核对清单与现有 WebP 文件名')
    parser.add_argument('--check-dist', nargs='?', const=ROOT / 'dist', type=Path, metavar='DIR', help='只读对比工作簿与 dist（默认 ./dist）；列出各分类缺失的 WebP，有缺失时退出码为 1')
    parser.add_argument('--sheet', help='工作簿工作表名；默认当前活动工作表')
    parser.add_argument('--dry-run', action='store_true', help='只统计，不写入任何文件')
    args = parser.parse_args()
    try:
        if not args.workbook.is_file():
            raise ValueError(f'工作簿不存在：{args.workbook}')
        if not args.dry_run and (args.target.is_symlink() or not args.target.is_dir()):
            raise ValueError(f'输出目标应为已存在的真实目录：{args.target}')
        if args.check_dist is not None and args.source is not None:
            raise ValueError('--check-dist 对比工作簿与 dist；不要同时指定 --source（两者是不同的输入目录）')
        if args.check_dist is not None and args.dry_run:
            raise ValueError('--check-dist 已是只读检查；不要同时指定 --dry-run')
        groups, total = parse_records(read_rows(args.workbook, args.sheet))
        if args.check_dist is not None:
            return show_dist_comparison(groups,args.check_dist)
        target = args.target.resolve()
        if target in args.workbook.resolve().parents:
            raise ValueError('输出目标不能包含源工作簿')
        for folder in groups:
            if '/' in folder or '\\' in folder or folder in {'.', '..'} or any(ord(ch) < 32 for ch in folder):
                raise ValueError(f'图标集名不能用作 JSON 文件名：{folder!r}')
        if args.source is not None:
            if not args.source.is_dir():
                raise ValueError(f'源目录不存在：{args.source}')
            # 给显式 --source 时检查每条链接文件是否和该目录的 WebP 名称一致，不猜测重命名。
            for folder, entries in groups.items():
                actual = {p.stem: p.name for p in (args.source / folder).glob('*.webp')} if (args.source / folder).is_dir() else {}
                if any(actual.get(Path(e['name']).stem) != e['name'] for e in entries):
                    raise ValueError(f'工作簿与 {args.source / folder} 的 WebP 文件名不匹配：{folder}')
        if args.dry_run:
            print(f'预览：{len(groups)} 个图标集，{total} 条链接；目标目录不做修改：{target}', flush=True)
        else:
            staging = mkdtemp(prefix='.build-123pan-', dir=target.parent)
            try:
                output = staging + '/stage'
                backup = staging + '/backup'
                os.mkdir(output)
                os.mkdir(backup)
                for folder, entries in sorted(groups.items()):
                    (Path(output) / (folder + '.json')).write_text(json.dumps(group_output(folder, entries), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                # 只替换本次生成的清单文件名；手工 JSON、子目录不会放进备份或删除。
                taken = []
                moved_back = []
                try:
                    for name in sorted(groups):
                        filename = name + '.json'
                        dest = target / filename
                        if dest.is_symlink() or (dest.exists() and not dest.is_file()):
                            raise ValueError(f'目标不是普通文件，拒绝覆盖：{dest}')
                        taken.append(filename)
                        if dest.exists():
                            os.replace(dest, Path(backup) / filename)
                            moved_back.append(filename)
                        os.replace(Path(output) / filename, dest)
                except BaseException:
                    for filename in reversed(taken):
                        dest = target / filename
                        if dest.is_file() and not dest.is_symlink():
                            dest.unlink()
                        old = Path(backup) / filename
                        if old.is_file():
                            os.replace(old, dest)
                    raise
            finally:
                shutil.rmtree(staging, ignore_errors=True)
            print(f'完成：{len(groups)} 份 123pan JSON，共 {total} 条图片链接；目标：{target}', flush=True)
        summary = '\n'.join(f'  {folder}.json: {len(entries)} 个图标' for folder, entries in sorted(groups.items()))
        print(summary, flush=True)
    except (OSError, ValueError, BadZipFile) as exc:
        parser.exit(1, f'错误：{exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
