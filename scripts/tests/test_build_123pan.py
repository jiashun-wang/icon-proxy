#!/usr/bin/env python3
"""123pan 生成器的离线回归，用临时工作簿和目录，不修改真实清单或图片。"""
from contextlib import redirect_stdout
import io
import json
import shutil
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import importlib.util

spec = importlib.util.spec_from_file_location('build_123pan', Path(__file__).resolve().parent.parent / 'build-123pan.py')
subject = importlib.util.module_from_spec(spec)
spec.loader.exec_module(subject)


def make_book(path, values, *, inline=True, active=0, files=None):
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    relns = 'http://schemas.openxmlformats.org/package/2006/relationships'
    office = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    strings = []
    if not inline:
        strings = list(dict.fromkeys(text for rows in values for row in rows for text in row[:4] if text is not None))
    sheets = []
    rels = [f'<Relationship Id="rStyles" Type="{office}/styles" Target="styles.xml"/>']
    if not inline:
        rels.append(f'<Relationship Id="rSst" Type="{office}/sharedStrings" Target="sharedStrings.xml"/>')
    extra = files or {}
    for number, rows in enumerate(values):
        rel_id = f'r{number}'
        rels.append(f'<Relationship Id="{rel_id}" Type="{office}/worksheet" Target="worksheets/sheet{number + 1}.xml"/>')
        sheets.append(f'<sheet name="表{number + 1}" sheetId="{number + 1}" r:id="{rel_id}"/>')
        xml_rows = []
        for row_no, row in enumerate(rows, 1):
            if len(row) > 4:
                raise ValueError('test row has too many columns')
            cells = []
            for col, text in zip('ABCD', row):
                address = f'{col}{row_no}'
                if text is None or text == '':
                    continue
                if inline:
                    cells.append(f'<c r="{address}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>')
                else:
                    index = strings.index(text)
                    cells.append(f'<c r="{address}" t="s"><v>{index}</v></c>')
            xml_rows.append(f'<row r="{row_no}">{"".join(cells)}</row>')
        extra[f'xl/worksheets/sheet{number + 1}.xml'] = f'<worksheet xmlns="{ns}"><sheetData>{"".join(xml_rows)}</sheetData></worksheet>'
    extra['xl/workbook.xml'] = f'<workbook xmlns="{ns}" xmlns:r="{office}"><bookViews><workbookView activeTab="{active}"/></bookViews><sheets>{"".join(sheets)}</sheets></workbook>'
    extra['xl/_rels/workbook.xml.rels'] = f'<Relationships xmlns="{relns}">{"".join(rels)}</Relationships>'
    if not inline:
        sst = ''.join(f'<si><t>{text}</t></si>' for text in strings)
        extra['xl/sharedStrings.xml'] = f'<sst xmlns="{ns}">{sst}</sst>'
    extra['_rels/.rels'] = f'<Relationships xmlns="{relns}"><Relationship Id="root" Type="{office}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    with ZipFile(path, 'w') as out:
        for name, text in extra.items():
            out.writestr(name, text)


def row(name, folder=None, url=None):
    return (name, folder or f'/场景-测试/{name}', '123', url or f'https://vip.123pan.cn/123/{name}.webp')


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.ctx = tempfile.TemporaryDirectory(prefix='123pan-tests-')
        self.root = Path(self.ctx.name)
        self.book = self.root / 'share.xlsx'
        self.out = self.root / 'web' / '123pan'
        self.out.mkdir(parents=True)

    def tearDown(self):
        self.ctx.cleanup()

    def run_tool(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', ['build-123pan.py', '--workbook', str(self.book), '--target', str(self.out), *args]), patch('sys.stdout', stdout), patch('sys.stderr', stderr):
            try:
                result = subject.main()
                return result if isinstance(result, int) else 0, stdout.getvalue(), stderr.getvalue()
            except SystemExit as error:
                return error.code, stdout.getvalue(), stderr.getvalue()

    def test_groups_links_and_preserves_manual_files(self):
        header = subject.HEADERS
        a, b = row('a+.webp', url='https://vip.123pan.cn/123/opaque-a.webp'), row('a+.webp', '/场景-另一集/子目录/a+.webp', 'https://vip.123pan.cn/123/opaque-b.webp')
        c = row('cook book.webp', '/场景-测试/子目录/cook book.webp', 'https://vip.123pan.cn/123/opaque%20cook.webp')
        make_book(self.book, [[header, a, b, c, ()]])
        preview = self.run_tool('--dry-run')
        self.assertEqual(preview[0], 0, preview)
        self.assertEqual(list(self.out.iterdir()), [])
        (self.out / '手工文件.json').write_bytes(b'keep')
        completed = self.run_tool()
        self.assertEqual(completed[0], 0, completed)
        self.assertEqual((self.out / '手工文件.json').read_bytes(), b'keep')
        self.assertEqual(sorted(x.name for x in self.out.glob('*.json')), sorted(['手工文件.json', '场景-另一集.json', '场景-测试.json']))
        result = json.loads((self.out / '场景-测试.json').read_text(), strict=True)
        self.assertEqual(result['name'], '场景-测试')
        self.assertEqual(result['icons'], [{'name': 'a+.webp', 'url': 'https://vip.123pan.cn/123/opaque-a.webp'}, {'name': 'cook book.webp', 'url': 'https://vip.123pan.cn/123/opaque%20cook.webp'}])
        first = (self.out / '场景-测试.json').read_bytes()
        self.assertEqual(self.run_tool()[0], 0)
        self.assertEqual((self.out / '场景-测试.json').read_bytes(), first)

    def test_shared_strings_and_active_sheet(self):
        # 工作簿有多个表时，无 --sheet 跟随 Excel 活动工作表。
        header = subject.HEADERS
        sheet_one = [header, row('wrong.webp')]
        sheet_two = [header, row('good.webp', '/场景-测试/子目录/good.webp', 'https://vip.123pan.cn/42/opaque.webp')]
        make_book(self.book, [sheet_one, sheet_two], inline=False, active=1)
        active = self.run_tool()
        self.assertEqual(active[0], 0, active)
        book = json.loads((self.out / '场景-测试.json').read_text())
        self.assertEqual(book['icons'], [{'name': 'good.webp', 'url': 'https://vip.123pan.cn/42/opaque.webp'}])
        explicit = self.run_tool('--sheet', '表1')[0]
        self.assertEqual(explicit, 0)
        self.assertEqual(json.loads((self.out / '场景-测试.json').read_text())['icons'][0]['name'], 'wrong.webp')
        self.assertEqual(json.loads((self.out / '场景-测试.json').read_text())['name'], '场景-测试')

    def test_reject_bad_records_without_modifying_existing(self):
        header = subject.HEADERS
        initial = row('good.webp')
        bad = lambda value: ('bad.webp', '/场景-测试/bad.webp', '123', value)
        wrong = lambda name: (name, f'/场景-测试/{name}', '123', f'https://example.org/123/{name}.webp')
        cases = [
            [header, initial, bad('http://vip.123pan.cn/123/bad.webp')],
            [header, initial, bad('https://user@example.org/123/bad.webp')],
            [header, initial, bad('https:///123/bad.webp')],
            [header, initial, bad('https://example.org/123/bad.png')],
            [header, initial, bad('https://example.org/123/bad.webp?next=x')],
            [header, initial, ('../bad.webp', '/场景-测试/../bad.webp', '123', 'https://example.org/123/bad.webp')],
            [header, initial, wrong('good.webp')],
            [header, initial, bad('https://example.org/123/../../outside.webp')],
            [header, initial, ('good.webp', '/场景-测试/good.webp', '123', initial[3])],
            [header, ('bad.webp', '/场景/../bad.webp', '1', 'https://example.org/bad.webp')],
            [header, ('bad.webp', '/场景/测试/', '1', 'https://example.org/a.webp')],
            [header, ('bad.webp', '/场景/测试/bad.webp', '0', 'https://example.org/a.webp')],
            [('错误表头',)],
        ]
        (self.out / '场景-测试.json').write_text('old')
        reasons = ['HTTP', '凭据', '无主机', '非 WebP', '查询', '..', '名称不匹配', '链接不是图标名', '重复链接', '.. 文件夹', '无文件', '零大小', '表头']
        for invalid_rows, reason in zip(cases, reasons):
            (self.out / '场景-测试.json').write_text('old')
            make_book(self.book, [invalid_rows])
            code, out, err = self.run_tool()
            self.assertNotEqual(code, 0, (reason, invalid_rows, (code, out, err)))
            self.assertIn('错误：',err)
            self.assertEqual((self.out/'场景-测试.json').read_text(),'old',reason)
        self.book.write_text('not zip')
        self.assertNotEqual(self.run_tool()[0],0)
        self.assertEqual((self.out/'场景-测试.json').read_text(),'old')

    def prepare_comparison(self, names_in_workbook, top_files, subfiles=(), extra_workbook=()):
        (self.out / '场景-测试.json').write_text('existing-json', encoding='utf-8')
        (self.out / '手动.json').write_text('manual', encoding='utf-8')
        dist = self.root / 'dist'
        for folder, files in (('合集', top_files), ('缺一整组', ('whole.webp', 'also missing.webp'))):
            (dist / folder).mkdir(parents=True)
            for name in files:
                (dist / folder / name).write_bytes(b'full-image-Bytes')
        for folder, files in subfiles:
            for name in files:
                nested = dist / folder
                nested.mkdir(parents=True, exist_ok=True)
                (nested / name).write_bytes(b'nested')
        (dist / '集合').mkdir()
        (dist / '集合' / 'empty.json').write_text('{}')
        (dist / '集合' / 'bad.txt').write_text('x')
        rows = [subject.HEADERS]
        for name, folder in names_in_workbook:
            rows.append((name, folder, '123', f'https://vip.123pan.cn/9/{len(rows)}-{name}.webp'))
        for name in extra_workbook:
            rows.append((name, f'/外部/{name}', '123', f'https://vip.123pan.cn/9/{name}.webp'))
        make_book(self.book, [rows])
        return dist

    def test_dist_check_reports_by_category_without_changing_files(self):
        dist = self.prepare_comparison(
            [('有一个.webp', '/合集/整个子目录/有一个.webp'), ('present.webp', '/合集/present.webp')],
            ('present.webp', 'Missing Case.webp', 'missing-中文.webp'),
            subfiles=[('合集/整个子目录', ('有一个.webp', '漏传.webp'))],
            extra_workbook=['远程.webp'],
        )
        before = {p: p.read_bytes() for p in (*self.out.rglob('*'), *dist.rglob('*')) if p.is_file()}
        result = self.run_tool('--check-dist', str(dist))
        self.assertEqual(result[0], 1, result)
        self.assertEqual(result, self.run_tool('--check-dist', str(dist)))
        after = {p: p.read_bytes() for p in (*self.out.rglob('*'), *dist.rglob('*')) if p.is_file()}
        self.assertEqual(before, after)
        lines = result[1].splitlines()
        self.assertIn('合集（缺 2 个）：',lines)
        self.assertIn('缺一整组（缺 2 个）：',lines)
        self.assertIn('缺失：2 个图标集，共 4 个 WebP。',lines)
        for expected in ('  Missing Case.webp','  missing-中文.webp','  also missing.webp','  whole.webp'):
            self.assertIn(expected,lines)
        self.assertNotIn('  present.webp',lines)
        self.assertIn('工作簿另有 2 条 dist 中不存在',result[1])
        self.assertTrue((dist / '合集' / 'missing-中文.webp').exists())
        self.assertEqual((self.out / '场景-测试.json').read_text(),'existing-json')

    def test_dist_check_no_missing_exits_zero_and_dist_must_exist(self):
        dist = self.prepare_comparison([('present.webp', '/合集/present.webp')], ('present.webp',))
        (dist / '缺一整组' / 'whole.webp').unlink()
        (dist / '缺一整组' / 'also missing.webp').unlink()
        result = self.run_tool('--check-dist', str(dist))
        self.assertEqual(result[0], 0, result)
        self.assertIn('缺失：无',result[1])
        self.assertEqual(self.run_tool('--check-dist',str(dist))[0],0)
        self.assertNotEqual(self.run_tool('--check-dist', str(self.root / 'not-in-real-world'))[0], 0)
        self.assertNotEqual(self.run_tool('--check-dist', str(dist), '--dry-run')[0], 0)
        conflict = self.run_tool('--check-dist',str(dist),'--source',str(self.root))
        self.assertNotEqual(conflict[0],0)
        self.assertIn('--check-dist',conflict[2])
        make_book(self.book, [[subject.HEADERS, ('present.webp', 'present.webp', '123', 'https://x/present.webp')]])
        bad = self.run_tool('--check-dist',str(dist))
        self.assertNotEqual(bad[0],0)
        self.assertIn('文件夹应位于 /图标集',bad[2])
        self.assertNotEqual(self.run_tool('--source',str(self.root),'--dry-run')[0],0)
        self.assertEqual((self.out / '场景-测试.json').read_text(),'existing-json')
        make_book(self.book, [[subject.HEADERS]])
        self.assertNotEqual(self.run_tool('--check-dist',str(dist))[0],0)
        better = self.root / 'another-dist'
        shutil.copytree(dist, better)
        make_book(self.book, [[subject.HEADERS, ('present.webp', '/合集/present.webp', '123', 'https://x/present.webp')]])
        self.assertEqual(self.run_tool('--check-dist', str(better))[0],0)
        self.assertEqual((self.out / '场景-测试.json').read_text(),'existing-json')

    def test_failed_replacement_rolls_back_generated_only(self):
        header = subject.HEADERS
        make_book(self.book, [[header, row('good.webp')]])
        (self.out/'场景-测试.json').write_text('old')
        real_replace=subject.os.replace
        def replace(src,dst):
            if Path(src).name=='场景-测试.json' and Path(src).parent.name=='stage':
                raise OSError('simulated publish failure')
            return real_replace(src,dst)
        with patch.object(subject.os,'replace',side_effect=replace):
            self.assertNotEqual(self.run_tool()[0],0)
        self.assertEqual((self.out/'场景-测试.json').read_text(),'old')
        self.assertFalse(list(self.out.glob('.build-123pan-*')))
        self.assertEqual(list(self.root.glob('.build-123pan-*')),[])


if __name__ == '__main__':
    unittest.main()
