#!/usr/bin/env python3
"""SVG 清晰度尺寸规则回归；不修改真实图片。"""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('svg_target', Path(__file__).resolve().parent.parent / 'lib' / 'svg_target.py')
svg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(svg)


class SvgTargetTest(unittest.TestCase):
    def test_literal_bounds_and_xml_prefixes(self):
        spec_svg = b'<?xml version="1.0"?><svg viewBox="0 0 24 24" width="24" height="24"><path/></svg>'
        self.assertEqual(svg.sized_zoom(spec_svg, 512), (512, 512))
        self.assertEqual(svg.sized_zoom(b'<!-- width="900" --><!DOCTYPE svg><svg width="24pt" height="12px"/>', 512), (512, 192))
        self.assertEqual(svg.sized_zoom(b'<!-- width="900" --><!DOCTYPE svg><svg width="24pt" height="12px"/>', 1024), (1024, 384))
        self.assertEqual(svg.sized_zoom(b'<svg height="12" width="24"/>',512), (512, 256))
        self.assertEqual(svg.sized_zoom(spec_svg, 0), 1.0)
        self.assertEqual(svg.sized_zoom(spec_svg, 512, 128), (128, 128))
        self.assertEqual(svg.sized_zoom(spec_svg, 512, 8), (8, 8))
        self.assertEqual(svg.sized_zoom(spec_svg, 6), 1.0)
        self.assertEqual(svg.sized_zoom(spec_svg, 6, 18), (18, 18))

    def test_rendered_em_and_numeric_size_match_librsvg(self):
        with tempfile.TemporaryDirectory() as name:
            d = Path(name)
            for content in (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" viewBox="0 0 24 24"><rect width="24" height="24" fill="red"/></svg>',
                '<svg xmlns="http://www.w3.org/2000/svg" width="0.94em" height="1em" viewBox="0 0 256 274"><rect x="0" y="0" width="256" height="274" fill="red"/></svg>',
                '<svg xmlns="http://www.w3.org/2000/svg" width="24.75" height="20.25"><rect width="24.75" height="20.25" fill="red"/></svg>',
            ):
                (d / 'probe.svg').write_text(content, encoding='utf-8')
                dimensions = svg.sized_zoom(content.encode('utf-8'), 512)
                subprocess.run(['rsvg-convert', '--width', str(dimensions[0]), '--height', str(dimensions[1]), '--output', str(d/'probe.png'), str(d/'probe.svg')], check=True)
                with (d / 'probe.png').open('rb') as f:
                    header = f.read(24)
                got = int.from_bytes(header[16:20], 'big'), int.from_bytes(header[20:24], 'big')
                self.assertEqual(got, dimensions)
                # 最大边至少 512，但比例由原生画布决定、不能被强制裁成正方形。
                self.assertGreaterEqual(max(got), 512)
                self.assertAlmostEqual(got[0]/got[1], dimensions[0]/dimensions[1], places=2)

    def test_reject_invalid_size_inputs(self):
        for value in ('0', '-2', 'not-a-length', 'auto', '100%', '100vw'):
            content = f'<svg width="{value}" height="24px"/>'.encode()
            with self.assertRaises((ValueError, OSError)):
                svg.sized_zoom(content, 512)
        with self.assertRaises(ValueError):
            svg.scale_for(24, 24, -1)
        with self.assertRaises(ValueError):
            svg.scale_for(24, 24, 512, -1)
        with self.assertRaises(ValueError):
            svg.scale_for(0, 24, 512)


if __name__ == '__main__':
    unittest.main()
