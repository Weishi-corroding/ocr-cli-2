import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import cv2
import numpy as np

from regions import compile_regions
from table_ocr import auto_layout, process

NS = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


class RegionTests(unittest.TestCase):
    def test_board_match_is_selective(self):
        page = np.full((1280, 976, 3), 255, dtype=np.uint8)
        for y, end in [(340,662), (507,568), (770,976), (985,976), (1041,662)]:
            cv2.line(page, (0,y), (end,y), (20,20,210), 2)
        self.assertEqual(len(auto_layout(cv2.resize(page, (1464,1920)))['regions']), 8)
        page[500:510] = 255
        self.assertEqual(auto_layout(page), {})
        self.assertEqual(auto_layout(np.full_like(page, (0,0,255))), {})

    def test_invalid_merge_and_duplicate_name(self):
        region = dict(name='A', x_edges=[0,30,60], y_edges=[0,20,40])
        bad = [[dict(region, merges=['A1:B1','B1:B2'])],
               [dict(region, merges=['A1:C1'])], [region,dict(region,name='a')]]
        for regions in bad:
            with self.subTest(regions=regions), self.assertRaises(ValueError):
                compile_regions(dict(reference_size=[60,40], regions=regions), 60, 40)

    def test_mixed_cells_and_sheet_scoped_corrections(self):
        # Region grids deliberately differ. Only the recognizer is stubbed.
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / 'input.png'
            image = np.full((80, 320, 3), 255, dtype=np.uint8)
            for x, y in [(30,25),(30,65),(111,65),(224,39)]:
                cv2.putText(image, '5', (x,y), cv2.FONT_HERSHEY_SIMPLEX, .6, (0,0,0), 2)
            cv2.imencode('.png',image)[1].tofile(str(source))
            layout = dict(reference_size=[160,40], regions=[
                dict(name='Left', x_edges=[0,40,80], y_edges=[0,20,40],
                     merges=['A1:B1'], headers=['A1:B1'], numbers=['B2']),
                dict(name='Right', x_edges=[90,160], y_edges=[0,40], numbers=['A1'])])
            profile = root / 'layout.json'
            profile.write_text(json.dumps(layout), encoding='utf8')
            out = root / 'result'
            args = SimpleNamespace(output=out, images=[source], layout=profile,
                                   xlsx_engine='stdlib', corrections=None, preview=False,
                                   threads=1, confidence=.97, overwrite=True)
            def run():
                readings = [('Header',1.), ('1/2',1.), ('-1.25',1.), ('1,000',1.)]
                with patch('rapidocr.RapidOCR'), patch('regions.recognize_cell',side_effect=readings):
                    process(args, source)
                return json.loads((out/'table.json').read_text(encoding='utf8'))
            original = run()
            self.assertEqual(original['sheets'][1]['values'], [[1000]])
            fixes = root / 'fix.json'
            fixes.write_text(json.dumps(dict(source_sha256=original['source_sha256'],
                                            cells={'Right!A1':dict(value='0.00')})),encoding='utf8')
            args.corrections = fixes
            result = run()
            left,right = result['sheets']
            self.assertEqual(left['values'], [['Header',None],['1/2',-1.25]])
            self.assertEqual(left['cells'][0]['bbox'],[0,0,160,40])
            self.assertEqual(right['values'],[[0.]])
            self.assertEqual(right['cells'][0]['decimals'],2)
            with ZipFile(out/'table.xlsx') as book:
                first,second = [ET.fromstring(book.read(f'xl/worksheets/sheet{i}.xml')) for i in (1,2)]
                self.assertEqual(first.find('.//x:mergeCell',NS).get('ref'),'A1:B1')
                self.assertEqual(first.find('.//x:c[@r="A2"]//x:t',NS).text,'1/2')
                self.assertEqual(float(second.find('.//x:c[@r="A1"]/x:v',NS).text),0.)
            source.write_bytes(source.read_bytes()+b'changed')
            with self.assertRaisesRegex(ValueError,'SHA256'):
                run()
