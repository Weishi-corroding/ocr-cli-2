"""Unit tests for template auto-matching, profile validation, PERIOD regex, and border trimming."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import unittest

import numpy as np

import regions
import table_ocr
import templates


PROFILES_DIR = Path(__file__).resolve().parent.parent / 'profiles'


class _FakeResult:
    def __init__(self, items):
        if items:
            self.txts = [t for t, _ in items]
            self.boxes = [b for _, b in items]
        else:
            self.txts = []
            self.boxes = None


def _fake_engine(texts, h=400, w=800):
    """Build a lightweight fake RapidOCR callable returning boxes for each text."""
    def _run(image, use_cls=False, use_det=True):
        ih, iw = image.shape[:2]
        items = []
        for idx, text in enumerate(texts):
            y0 = 10 + idx * 24
            y1 = min(ih - 2, y0 + 18)
            box = [[10, y0], [min(iw - 10, 120), y0], [min(iw - 10, 120), y1], [10, y1]]
            items.append((text, box))
        return _FakeResult(items)
    return _run


class TestProfilesAndTemplates(unittest.TestCase):
    def test_all_profiles_valid_json_and_compile_regions(self):
        profile_files = sorted(PROFILES_DIR.glob('*.json'))
        self.assertGreaterEqual(len(profile_files), 15)
        for path in profile_files:
            with self.subTest(profile=path.name):
                data = json.loads(path.read_text(encoding='utf-8'))
                self.assertIsInstance(data, dict)
                if 'regions' in data:
                    ref_w, ref_h = data['reference_size']
                    layout = copy.deepcopy(data)
                    layout.pop('match', None)
                    # Resolve dynamic_rows with synthetic boxes if present
                    if any(r.get('dynamic_rows') for r in layout['regions']):
                        fake_boxes = [
                            ('Header', 10, 50, 200, 75),
                            ('Row1', 10, 90, 200, 115),
                            ('Row2', 10, 130, 200, 155),
                        ]
                        layout = templates._resolve_dynamic_regions(layout, fake_boxes, ref_w, ref_h)
                        ref_w, ref_h = layout['reference_size']
                    compiled = regions.compile_regions(layout, ref_w, ref_h)
                    self.assertGreaterEqual(len(compiled), 1)

    def test_template_matching_distinguishes_all_profiles(self):
        cases = [
            ('commodity', (1280, 2581), ['FEI', 'MOPJ', 'Brt Fut', 'CP C4'], 'commodity'),
            ('bz-quote', (340, 668), ['BZ VALUE', 'BZN', 'MOPJ', 'PX SGX'], 'bz-quote'),
            ('ecb-naphtha-curve', (641, 1406), ['Live Naphtha Curve', 'MOPJ', 'NWE', 'CRK Roll'], 'ecb-naphtha-curve'),
            ('ecb-naphtha-curve-b', (672, 1338), ['Live Naphtha Curve', 'MOPJ', 'NWE', 'E/W BOX'], 'ecb-naphtha-curve-b'),
            ('ecb-lpg-wide', (528, 1872), ['Pro/Nap', 'C3 Spreads', 'FEI/MOPJ'], 'ecb-lpg-wide'),
            ('ecb-naphtha-spread', (464, 1760), ['石脑油产业链各产品价差', '较昨日'], 'ecb-naphtha-spread'),
            ('ecb-enmore-lpg', (267, 778), ['绝对价格', '相对价格', '今日下午5点收市'], 'ecb-enmore-lpg'),
            ('ginga-pg-pdh-3stack', (620, 708), ['PG内外价差估算', 'PDH利润估算'], 'ginga-pg-pdh-3stack'),
            ('ginga-cfr-window', (456, 1110), ['CFR GINGA TRADING WINDOW', 'CFRGINGA1'], 'ginga-cfr-window'),
            ('fis-crude-efs', (458, 709), ['Brt Fut', 'Brt SW', 'BDSS', 'Other Diffs'], 'fis-crude-efs'),
            ('fis-fuel-oil-board', (787, 1302), ['HSFO', 'VLSFO', 'SHFE FU', 'S380'], 'fis-fuel-oil-board'),
            ('fis-products-2x2', (735, 2183), ['Barge/Brt', 'MOPJ', 'Arb', 'HSFO EW'], 'fis-products-2x2'),
            ('fis-gasoil-3stack', (682, 977), ['Gasoil Outright', 'Month Spread', 'Gasoline', 'ICE GO Futures'], 'fis-gasoil-3stack'),
            ('fis-nwe-mopj', (410, 487), ['NWE Crk', 'NWE Nap', 'MOPJ', 'EW'], 'fis-nwe-mopj'),
            ('yitong-bz-morning', (1790, 1880), ['易通纯苯早报', '上下游', '纯苯'], 'yitong-bz-morning'),
            ('yitong-bz-evening', (1746, 1280), ['易通纯苯晚报', '货物类型'], 'yitong-bz-evening'),
        ]
        for name, (h, w), keywords, expected_stem in cases:
            with self.subTest(case=name):
                img = np.full((h, w, 3), 255, dtype=np.uint8)
                matched = templates.match_template(img, _fake_engine(keywords, h, w))
                expected_data = json.loads((PROFILES_DIR / f'{expected_stem}.json').read_text(encoding='utf-8'))
                if 'columns' in expected_data:
                    self.assertEqual(matched.get('columns'), expected_data['columns'])
                elif 'regions' in expected_data:
                    expected_names = [r['name'] for r in expected_data['regions']]
                    self.assertEqual([r['name'] for r in matched.get('regions', [])], expected_names)

    def test_unmatched_image_returns_empty(self):
        img = np.full((500, 500, 3), 255, dtype=np.uint8)
        self.assertEqual(templates.match_template(img, _fake_engine(['Random', 'Text'], 500, 500)), {})

    def test_period_regex_expanded(self):
        for label in ('Jan-27', 'Dec-26', 'Q1-28', '1H-27', '2H-27', 'CAL-27', 'Cal-27', 'CAL26', 'CAL28', 'BalMo', 'Balmo', 'Jan/Feb', 'Dec/Jan', '2027'):
            with self.subTest(label=label):
                self.assertIsNotNone(table_ocr.PERIOD.fullmatch(label))
        for non_period in ('Brt Fut', 'HSFO', '123.45', 'Month'):
            with self.subTest(non_period=non_period):
                self.assertIsNone(table_ocr.PERIOD.fullmatch(non_period))

    def test_trim_border_lines_removes_edges_preserves_interior(self):
        # Blank cell with 2px black border on top/bottom/left/right -> should have no ink after trimming
        blank_with_border = np.full((24, 60, 3), 255, dtype=np.uint8)
        blank_with_border[:2, :] = 0
        blank_with_border[-2:, :] = 0
        blank_with_border[:, :2] = 0
        blank_with_border[:, -2:] = 0
        trimmed_blank = table_ocr.trim_border_lines(blank_with_border)
        self.assertFalse(table_ocr.has_ink(trimmed_blank))

        # Cell with interior '-' / '-1.20' -> interior ink must be preserved
        with_minus = blank_with_border.copy()
        with_minus[11:13, 18:28] = 0
        trimmed_minus = table_ocr.trim_border_lines(with_minus)
        self.assertTrue(table_ocr.has_ink(trimmed_minus))


if __name__ == '__main__':
    unittest.main()
