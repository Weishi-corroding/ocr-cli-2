"""Local table screenshot -> grid/crops -> OCR -> reviewable JSON/CSV/XLSX."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps

_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
PERIOD = re.compile(
    rf"^(?:{_MONTH}[- ]?\d{{2,4}}|{_MONTH}/{_MONTH}(?:[- ]?\d{{2,4}})?|[QH][1-4][- ]?\d{{2,4}}|[12]H[- ]?\d{{2,4}}|CAL[- ]?\d{{2,4}}|20\d{{2}}|BalMo)$",
    re.I,
)
NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")


def column_name(n):
    result = ''
    while n:
        n, mod = divmod(n - 1, 26)
        result = chr(65 + mod) + result
    return result


def save_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def read_image(path):
    with Image.open(path) as src:
        return cv2.cvtColor(np.array(ImageOps.exif_transpose(src).convert('RGB')), cv2.COLOR_RGB2BGR)


def runs(indices):
    result = []
    for value in indices:
        if not result or value > result[-1][-1] + 1:
            result.append([int(value)])
        else:
            result[-1].append(int(value))
    return result


def detect_columns(image):
    """Find continuous vertical rules, including faint gray screenshot rules."""
    height, width = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    mask = (gray < 228).astype('uint8') * 255
    vertical = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((max(15, height // 4), 1), 'uint8'))
    rule_fraction = (vertical > 0).mean(axis=0) > .23
    neutral = image.max(axis=2).astype('int16') - image.min(axis=2).astype('int16') < 15
    projection = ((gray < 228) & neutral).mean(axis=0) > .53
    candidates = np.flatnonzero(rule_fraction | projection)
    edges = [round(np.mean(group)) for group in runs(candidates)]
    edges = [0] + [x for x in edges if 3 < x < width - 3] + [width]
    filtered = [edges[0]]
    for x in edges[1:-1]:
        if x - filtered[-1] >= 8:
            filtered.append(x)
    if width - filtered[-1] < 8 and len(filtered) > 1:
        filtered[-1] = width
    else:
        filtered.append(width)
    if len(filtered) < 3:
        raise ValueError('未检测到足够的垂直表格线，请用 --layout 指定 x_edges。')
    return filtered


def normalize(raw, numeric):
    text = raw.strip().replace('−', '-').replace('–', '-').replace('—', '-')
    if not text:
        return None, None
    if not numeric:
        return text, None
    text = re.sub(r'\s+', '', text)
    # Only normalize unambiguous number punctuation, never invent digits or signs.
    if re.fullmatch(r'-?\d{1,3}(?:,\d{3})+(?:\.\d+)?', text):
        text = text.replace(',', '')
    if NUMBER.fullmatch(text):
        decimals = len(text.split('.')[1]) if '.' in text else 0
        return float(text) if decimals else int(text), decimals
    return text, None


def trim_border_lines(crop):
    """Strip 1-2px dark border lines on crop edges without touching interior ink."""
    if crop is None or not crop.size:
        return crop
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    top, bottom, left, right = 0, h, 0, w
    for _ in range(2):
        if bottom - top > 4 and (gray[top, left:right] < 130).mean() > 0.7:
            top += 1
        if bottom - top > 4 and (gray[bottom - 1, left:right] < 130).mean() > 0.7:
            bottom -= 1
        if right - left > 4 and (gray[top:bottom, left] < 130).mean() > 0.7:
            left += 1
        if right - left > 4 and (gray[top:bottom, right - 1] < 130).mean() > 0.7:
            right -= 1
    return crop[top:bottom, left:right]


def prepare_cell(crop, variant='color', scale=4):
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    if variant == 'binary':
        # max-channel preserves saturated blue/magenta digits on pale colored fills.
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        crop = cv2.cvtColor((gray > 155).astype('uint8') * 255, cv2.COLOR_GRAY2BGR)
    return cv2.copyMakeBorder(crop, 8, 8, 12, 12, cv2.BORDER_CONSTANT, value=(255, 255, 255))


def recognize_cell(engine, crop, variant='color', multiline=False):
    if crop is None or not crop.size or crop.shape[0] < 4 or crop.shape[1] < 4:
        return '', 0.0
    prepared = prepare_cell(crop, variant)
    try:
        result = engine(prepared, use_det=multiline, use_cls=False)
    except Exception:
        padded = cv2.copyMakeBorder(prepared, 16, 16, 16, 16, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        try:
            result = engine(padded, use_det=multiline, use_cls=False)
        except Exception:
            return '', 0.0
    if not result.txts:
        return '', 0.0
    if multiline:
        return '\n'.join(result.txts), min(float(s) for s in result.scores)
    return result.txts[0], float(result.scores[0])


def has_ink(crop):
    if crop is None or not crop.size or crop.shape[0] < 4 or crop.shape[1] < 4:
        return False
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    # Empty cells remain empty, including pale yellow/blue fills and zero values.
    return int(np.count_nonzero(gray < 130)) >= 4


def label_rows(engine, image, x_edges):
    width = x_edges[1]
    if width < 4:
        raise ValueError('首列过窄，无法识别期间标签；请用 --layout 明确指定 x_edges 和 y_edges。')
    col_slice = image[:, 1:width-1]
    if col_slice.shape[1] < 2 or col_slice.shape[0] < 2:
        raise ValueError('无法从首列识别期间标签；请用 --layout 明确指定 y_edges 和 header_rows。')
    scales = [s for s in (4, 2, 1) if col_slice.shape[0] * s <= 3200] or [1]
    result = None
    used_scale = scales[0]
    last_error = None
    for scale in scales:
        crop = cv2.resize(col_slice, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC) if scale != 1 else col_slice
        try:
            candidate = engine(crop, use_cls=False)
            if candidate.boxes is not None and candidate.txts:
                result = candidate
                used_scale = scale
                break
        except Exception as error:
            last_error = error
    if result is None:
        if last_error is not None:
            raise ValueError(f'首列 OCR 失败（{last_error}）；请用 --layout 明确指定 y_edges 和 header_rows。') from last_error
        raise ValueError('无法从首列识别期间标签；请用 --layout 明确指定 y_edges 和 header_rows。')
    found = []
    if result.boxes is not None:
        for text, score, box in zip(result.txts, result.scores, result.boxes):
            text = re.sub(r'\s+', '', text).replace('–', '-').replace('−', '-')
            if PERIOD.fullmatch(text):
                found.append((float(np.mean(box[:, 1])) / used_scale, text, float(score)))
    found.sort()
    if len(found) < 2:
        raise ValueError('无法从首列识别期间标签；请用 --layout 明确指定 y_edges 和 header_rows。')
    centers = [row[0] for row in found]
    step = float(np.median(np.diff(centers)))
    # Do not silently skip an OCR-missed row.
    if max(np.diff(centers)) > step * 1.65:
        raise ValueError('首列存在未识别的行，请用 --layout 提供完整 y_edges，避免漏行。')
    edges = [max(0, round(centers[0] - step / 2))]
    edges += [round((a + b) / 2) for a, b in zip(centers, centers[1:])]
    edges += [min(image.shape[0], round(centers[-1] + step / 2))]
    return edges, found


def write_csv(path, rows):
    # UTF-8 BOM allows Excel on Windows to read Chinese directly.
    with open(path, 'w', newline='', encoding='utf-8-sig') as stream:
        csv.writer(stream).writerows(rows)


def find_artifact_runtime():
    config = Path(__file__).with_name('.runtime.json')
    if config.exists():
        value = json.loads(config.read_text(encoding='utf-8'))
        if Path(value.get('node', '')).is_file() and Path(value.get('modules', '')).is_dir():
            return value
    node = os.environ.get('TABLE_OCR_NODE')
    modules = os.environ.get('TABLE_OCR_NODE_MODULES')
    if node and modules:
        return {'node': node, 'modules': modules}
    roots = [Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies']
    for root in roots:
        for executable in ('node/bin/node.exe', 'node/bin/node'):
            if (root / executable).is_file() and (root / 'node/node_modules/@oai/artifact-tool').is_dir():
                return {'node': str(root / executable), 'modules': str(root / 'node/node_modules')}
    return None


def export_xlsx(data_path, engine='auto', preview=False):
    runtime = find_artifact_runtime() if engine != 'stdlib' else None
    if engine == 'artifact' and not runtime:
        raise ValueError('Artifact Tool 不可用，请设置 TABLE_OCR_NODE / TABLE_OCR_NODE_MODULES，或使用 --xlsx-engine stdlib。')
    if runtime:
        exporter = Path(__file__).with_name('export_workbook.mjs')
        if not exporter.exists():
            exporter = Path(sys.prefix) / 'share/table-image-ocr/export_workbook.mjs'
        # The local checkout junction is prepared during setup. On another machine,
        # use a temporary copy beside a symlink without altering dependency folders.
        if not exporter.with_name('node_modules').exists():
            raise ValueError('请先在 CLI 目录建立指向 TABLE_OCR_NODE_MODULES 的 node_modules 链接，或使用 --xlsx-engine stdlib。')
        command = [runtime['node'], str(exporter), str(data_path)]
        if preview:
            command.append('--preview')
        subprocess.run(command, check=True)
        return 'artifact'
    from xlsx_fallback import export
    export(json.loads(Path(data_path).read_text(encoding='utf-8')), Path(data_path).parent / 'table.xlsx')
    return 'stdlib'


def auto_layout(image, engine=None):
    """Auto-select a layout profile using templates.match_template."""
    from templates import match_template
    return match_template(image, engine)


def process(args, source):
    start = time.time()
    image = read_image(source)
    height, width = image.shape[:2]
    out = Path(args.output) if len(args.images) == 1 else Path(args.output) / source.stem
    if (out / 'table.json').exists() and not args.overwrite:
        raise ValueError(f'{out} 已有结果；请选择新目录或加 --overwrite。')
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    corrections = None
    if args.corrections:
        corrections = json.loads(Path(args.corrections).read_text(encoding='utf-8'))
        if corrections.get('source_sha256') != source_hash:
            raise ValueError('corrections 的 SHA256 与当前图片不一致，禁止复用另一张图的数据。')
    out.mkdir(parents=True, exist_ok=True)
    from rapidocr import RapidOCR
    engine = RapidOCR(params={'EngineConfig.onnxruntime.intra_op_num_threads': args.threads})
    layout = json.loads(Path(args.layout).read_text(encoding='utf-8')) if args.layout else auto_layout(image, engine)
    if 'regions' in layout:
        from regions import process_regions
        return process_regions(args, source, image, out, source_hash, layout, corrections, engine, start)
    x_edges = layout.get('x_edges') or detect_columns(image)
    if layout.get('columns') and not layout.get('x_edges'):
        target_cols = len(layout['columns'])
        while len(x_edges) - 1 > target_cols and len(x_edges) > 3:
            widths = [b - a for a, b in zip(x_edges, x_edges[1:])]
            median_w = float(np.median(widths))
            left_w, right_w = widths[0], widths[-1]
            left_blank = not has_ink(image[:, x_edges[0]:x_edges[1]])
            right_blank = not has_ink(image[:, x_edges[-2]:x_edges[-1]])
            if right_blank and (not left_blank or right_w <= left_w):
                x_edges.pop()
            elif left_blank and (not right_blank or left_w < right_w):
                x_edges.pop(0)
            elif min(left_w, right_w) < 0.6 * median_w:
                x_edges.pop(1 if left_w < right_w else -2)
            else:
                break
    if layout.get('reference_size'):
        if not layout.get('x_edges'):
            raise ValueError('reference_size 必须配合完整 x_edges。')
        reference_width, reference_height = layout['reference_size']
        x_edges = [round(x * width / reference_width) for x in x_edges]
        if layout.get('y_edges'):
            y_edges = [round(y * height / reference_height) for y in layout['y_edges']]
            labels = []
        else:
            data_edges, labels = label_rows(engine, image, x_edges)
            count = layout.get('header_rows', args.header_rows)
            y_edges = [round(i * data_edges[0] / count) for i in range(count)] + data_edges if count else data_edges
    elif layout.get('y_edges'):
        y_edges, labels = layout['y_edges'], []
    else:
        data_edges, labels = label_rows(engine, image, x_edges)
        count = layout.get('header_rows', args.header_rows)
        y_edges = [round(i * data_edges[0] / count) for i in range(count)] + data_edges if count else data_edges
    header_rows = layout.get('header_rows', args.header_rows)
    for axis, edges, limit in [('x', x_edges, width), ('y', y_edges, height)]:
        if len(edges) < 2 or edges[0] < 0 or edges[-1] > limit or any(a >= b for a, b in zip(edges, edges[1:])):
            raise ValueError(f'{axis}_edges 必须递增且在图片边界内。')
    if header_rows < 0 or header_rows >= len(y_edges)-1:
        raise ValueError('header_rows 必须小于总行数。')
    rows, cols = len(y_edges)-1, len(x_edges)-1
    print(f'{source.name}: {cols} columns, {rows-header_rows} data rows, {header_rows} header rows', flush=True)
    for directory in ('cells', 'tiles'):
        (out / directory).mkdir(exist_ok=True)
    shutil.copyfile(source, out / f'source{source.suffix.lower()}')
    save_json(out / 'layout.json', {'reference_size': [width, height], 'header_rows': header_rows, 'x_edges': x_edges, 'y_edges': y_edges})
    # Large tiles for human reading, with enough context; cells provide exact OCR input.
    for c in range(0, cols, 6):
        tile = image[:, x_edges[c]:x_edges[min(c+6, cols)]]
        cv2.imencode('.png', tile)[1].tofile(str(out / 'tiles' / f'columns_{c+1:02d}-{min(c+6,cols):02d}.png'))
    overlay = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(overlay)
    for x in x_edges:
        draw.line((min(x,width-1),0,min(x,width-1),height-1), fill='#FF5000')
    for y in y_edges:
        draw.line((0,min(y,height-1),width-1,min(y,height-1)), fill='#FF5000')
    overlay.save(out / 'grid.png')
    cells, values, review = [], [], []
    for row in range(rows):
        values.append([])
        for col in range(cols):
            address = f'{column_name(col+1)}{row+1}'
            x0, x1 = x_edges[col:col+2]
            y0, y1 = y_edges[row:row+2]
            raw_crop = image[y0:y1, x0:x1]
            dy0, dy1 = (3, 2) if (y1 - y0) >= 8 else (1, 1)
            dx0, dx1 = (3, 2) if (x1 - x0) >= 8 else (1, 1)
            crop = trim_border_lines(image[y0+dy0:y1-dy1, x0+dx0:x1-dx1])
            relative = f'cells/{address}.png'
            cv2.imencode('.png', raw_crop)[1].tofile(str(out / relative))
            numeric = row >= header_rows and col > 0
            raw, score = ('', None)
            variants = []
            if has_ink(crop):
                raw, score = recognize_cell(engine, crop, multiline=row < header_rows)
            value, decimals = normalize(raw, numeric)
            reasons = []
            if numeric and raw and (decimals is None or score < args.confidence):
                retry, retry_score = recognize_cell(engine, crop, 'binary')
                variants.append({'text': retry, 'score': retry_score})
                retry_value, retry_decimals = normalize(retry, True)
                disagreed = retry_value != value
                if retry_decimals is not None and (decimals is None or retry_score > score):
                    value, decimals = retry_value, retry_decimals
                if disagreed:
                    reasons.append('预处理两次识别不一致')
            if numeric and score is not None and not raw:
                reasons.append('有文字像素但未识别到文字')
            if score is not None and score < args.confidence:
                reasons.append('OCR 置信度低')
            if numeric and value is not None and decimals is None:
                reasons.append('数值格式不匹配')
            if row >= header_rows and col == 0 and not PERIOD.fullmatch(str(value or '')):
                reasons.append('期间标签不匹配')
            cell = {'address': address, 'row': row, 'column': col, 'bbox': [x0,y0,x1,y1], 'raw': raw,
                    'value': value, 'decimals': decimals, 'confidence': score, 'crop': relative,
                    'alternatives': variants, 'review_reasons': reasons}
            cells.append(cell)
            values[-1].append(value)
            if reasons:
                review.append(cell)
        print(f'  OCR row {row+1}/{rows}', flush=True)
    # Explicit supplied header/merge metadata, never infer missing numeric content.
    for address, value in layout.get('header_values', {}).items():
        cell = next((cell for cell in cells if cell['address'] == address), None)
        if cell is None or cell['row'] >= header_rows:
            raise ValueError(f'header_values 只能指定表头：{address}')
        cell['value'] = value
        cell['header_override'] = True
        cell['review_reasons'] = []
        values[cell['row']][cell['column']] = value
    # A correction file belongs to one exact source, never to a reusable layout.
    if corrections:
        unknown = set(corrections.get('cells', {})) - {cell['address'] for cell in cells}
        if unknown:
            raise ValueError(f'corrections 包含不存在的单元格：{sorted(unknown)}')
        for cell in cells:
            if cell['address'] in corrections.get('cells', {}):
                correction = corrections['cells'][cell['address']]
                cell['value'], cell['decimals'] = normalize(str(correction['value']) if correction['value'] is not None else '', cell['row'] >= header_rows and cell['column'] > 0)
                cell['correction'] = correction
                values[cell['row']][cell['column']] = cell['value']
                cell['review_reasons'] = []
        review = [cell for cell in cells if cell['review_reasons']]
    review = [cell for cell in cells if cell['review_reasons']]
    headers = layout.get('columns') or []
    if not headers:
        for col in range(cols):
            parts = [str(values[r][col]) for r in range(header_rows) if values[r][col] is not None]
            headers.append(' / '.join(parts) or f'Column {col+1}')
    if len(headers) != cols:
        raise ValueError('columns 数量必须与图片列数一致。')
    data = {'source': source.name, 'source_sha256': source_hash, 'size': [width,height],
            'header_rows': header_rows, 'columns': headers, 'values': values, 'cells': cells,
            'merges': layout.get('merges', []), 'review_count': len(review)}
    save_json(out / 'table.json', data)
    write_csv(out / 'table.csv', [headers] + values[header_rows:])
    save_json(out / 'review.json', review)
    write_csv(out / 'review.csv', [['Cell','Raw OCR','Value','Confidence','Reason','Crop']] + [[c['address'],c['raw'],c['value'],c['confidence'],'; '.join(c['review_reasons']),c['crop']] for c in review])
    backend = export_xlsx(out / 'table.json', args.xlsx_engine, args.preview)
    report = {'source': source.name, 'source_sha256': source_hash, 'columns': cols,
              'data_rows': rows-header_rows, 'header_rows': header_rows,
              'numeric_cells': sum(isinstance(c['value'],(float,int)) for c in cells if c['row'] >= header_rows),
              'blank_data_cells': sum(c['value'] is None for c in cells if c['row'] >= header_rows),
              'review_count': len(review), 'xlsx_engine': backend, 'elapsed_seconds': round(time.time()-start,2)}
    save_json(out / 'report.json', report)
    print(json.dumps(report, ensure_ascii=False), flush=True)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='切分有网格线的表格截图，逐格本地 OCR，导出 XLSX / CSV / JSON。')
    parser.add_argument('images', nargs='+', type=Path, help='PNG/JPG/WebP 图片；支持多张批量处理')
    parser.add_argument('-o','--output', default='outputs/ocr', help='结果目录')
    parser.add_argument('--layout', help='单表或多分区网格 JSON，省略时尝试匹配内置能源报价版式')
    parser.add_argument('--header-rows', type=int, default=3, help='表头行数，默认 3')
    parser.add_argument('--corrections', help='仅适用于同一源图 SHA256 的人工核对值 JSON')
    parser.add_argument('--confidence', type=float, default=.97)
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--xlsx-engine', choices=['auto','artifact','stdlib'], default='auto')
    parser.add_argument('--preview', action='store_true', help='Artifact Tool 可用时渲染表格预览')
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args(argv)
    if args.header_rows < 0 or not 0 <= args.confidence <= 1 or args.threads < 1:
        parser.error('header-rows >= 0、confidence 在 0..1、threads >= 1')
    failed = 0
    for source in args.images:
        try:
            process(args, source)
        except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
            failed += 1
            print(f'ERROR {source}: {error}', file=sys.stderr, flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
