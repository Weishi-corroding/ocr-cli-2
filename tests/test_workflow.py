import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import cv2

from table_ocr import detect_columns, normalize, read_image
from xlsx_fallback import export

ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / 'outputs/commodity/table.json'
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def xml_sheet(path, sheet=1):
    with ZipFile(path) as z:
        return ET.fromstring(z.read(f'xl/worksheets/sheet{sheet}.xml'))


class WorkflowTests(unittest.TestCase):
    def test_numeric_sign_and_precision(self):
        self.assertEqual(normalize('−0.375', True), (-.375, 3))
        self.assertEqual(normalize('0.00', True), (0.0, 2))
        self.assertEqual(normalize('', True), (None, None))
        # A colon must stay visible for human review, never become a decimal silently.
        self.assertEqual(normalize('1:20', True), ('1:20', None))

    @unittest.skipUnless(RESULT.exists(), 'Run the sample workflow first')
    def test_reference_image_grid_and_source_values(self):
        data = json.loads(RESULT.read_text(encoding='utf-8'))
        source = ROOT / 'outputs/commodity/source.png'
        self.assertEqual(len(detect_columns(read_image(source)))-1, 27)
        self.assertEqual(len(detect_columns(cv2.resize(read_image(source),None,fx=2,fy=2)))-1,27)
        values = data['values']
        self.assertEqual((len(values)-3,len(values[0])),(31,27))
        self.assertEqual([values[3][0],values[24][0],values[25][0],values[30][0],values[31][0],values[32][0],values[33][0]],
                         ['Dec-26','Sep-28','Q1-27','Q2-28','H1-27','H2-27','2027'])
        self.assertEqual(values[3][17:19],[92.625,.625])
        self.assertEqual(values[4][26],1.20)
        self.assertEqual(values[5][5],-15.25)
        self.assertEqual(values[20][9],-5.0)
        self.assertEqual(values[21][3],0.0)
        self.assertIsNone(values[3][1])
        self.assertIsNone(values[24][2])
        self.assertIsNone(values[33][3])
        self.assertEqual(values[33][-2:],[-1.53,5.25])
        self.assertEqual(sum(isinstance(v,(int,float)) for row in values[3:] for v in row),735)
        self.assertEqual(sum(v is None for row in values[3:] for v in row),71)
        self.assertEqual(data['review_count'],0)

    @unittest.skipUnless(RESULT.exists(), 'Run the sample workflow first')
    def test_portable_xlsx_is_numeric_and_preserves_blanks(self):
        data=json.loads(RESULT.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'portable.xlsx'
            export(data,path)
            root=xml_sheet(path)
            cells={c.get('r'):c for c in root.findall('.//s:sheetData/s:row/s:c',NS)}
            self.assertNotIn('B4',cells)
            self.assertNotIn('C25',cells)
            self.assertEqual(float(cells['AA5'].find('s:v',NS).text),1.2)
            self.assertEqual(float(cells['S11'].find('s:v',NS).text),-.5)
            self.assertEqual(float(cells['D22'].find('s:v',NS).text),0)
            self.assertNotEqual(cells['AA5'].get('t'),'inlineStr')
            self.assertEqual(root.find('s:sheetViews/s:sheetView/s:pane',NS).get('ySplit'),'3')
            self.assertEqual(len(root.findall('s:mergeCells/s:mergeCell',NS)),12)
            self.assertEqual(xml_sheet(path,2).find('s:autoFilter',NS).get('ref'),'A1:AA32')

    @unittest.skipUnless(RESULT.with_suffix('.xlsx').exists(), 'Run the sample workflow first')
    def test_saved_artifact_xlsx_cells(self):
        root=xml_sheet(RESULT.with_suffix('.xlsx'))
        cells={c.get('r'):c for c in root.findall('.//s:sheetData/s:row/s:c',NS)}
        for address,expected in {'AA5':1.2,'R4':92.625,'S11':-.5,'F10':-74.75,'AA34':5.25}.items():
            self.assertEqual(float(cells[address].find('s:v',NS).text),expected)
            self.assertNotIn(cells[address].get('t'),['s','inlineStr'])
        self.assertTrue('B4' not in cells or cells['B4'].find('s:v',NS) is None)
        self.assertEqual(root.find('s:sheetViews/s:sheetView/s:pane',NS).get('ySplit'),'3')


if __name__ == '__main__':
    unittest.main()
