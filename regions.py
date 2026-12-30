"""Region-specific grids for screenshots with multiple tables."""
from __future__ import annotations

import re
import shutil
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw

from table_ocr import column_name, export_xlsx, normalize, recognize_cell, save_json, write_csv


def point(address, rows, cols):
    match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})', address)
    if not match:
        raise ValueError(f'地址无效 {address}')
    col = 0
    for letter in match[1]:
        col = col * 26 + ord(letter) - 64
    row = int(match[2])
    if row > rows or col > cols:
        raise ValueError(f'地址越界 {address}')
    return row - 1, col - 1


def rectangles(ranges, rows, cols):
    for item in ranges:
        start, _, end = item.partition(':')
        r, c = point(start, rows, cols)
        y, x = point(end or start, rows, cols)
        if y < r or x < c:
            raise ValueError(f'范围倒置 {item}')
        yield (r, c), (y, x), {(i,j) for i in range(r,y+1) for j in range(c,x+1)}


def compile_regions(layout, width, height):
    reference = layout.get('reference_size')
    if not isinstance(reference, list) or len(reference) != 2 or any(
            not isinstance(v, int) or v <= 0 for v in reference):
        raise ValueError('分区需要有效的 reference_size')
    if not layout['regions']:
        raise ValueError('regions 不能为空')
    names = set()
    compiled = []
    for region in layout['regions']:
        name = region.get('name', '')
        if (not name.strip() or len(name) > 31 or name.casefold() in names
                or re.search(r"[\\/:*?!\[\]\x00-\x1f]", name) or name.startswith("'") or name.endswith("'")):
            raise ValueError(f'分区名无效或重复 {name}')
        names.add(name.casefold())
        edges = []
        for key, size, ref in zip(('x_edges','y_edges'), (width,height), reference):
            axis = [round(v * size / ref) for v in region.get(key, [])]
            if (len(axis) < 2 or axis[0] < 0 or axis[-1] > size
                    or any(b - a < 6 for a,b in zip(axis,axis[1:]))):
                raise ValueError(f'{name} 的 {key} 越界、顺序错误或格子过小')
            edges.append(axis)
        xs, ys = edges
        rows, cols = len(ys)-1, len(xs)-1
        spans, covered = {}, set()
        for start, end, area in rectangles(region.get('merges', []), rows, cols):
            if len(area) == 1 or area & covered:
                raise ValueError(f'{name} 的合并范围重叠或仅有一格')
            spans[start] = end
            covered.update(area)
        fields = {}
        for key in ('numbers', 'headers'):
            fields[key] = set()
            for _, _, area in rectangles(region.get(key, []), rows, cols):
                fields[key].update(area)
        compiled.append(dict(name=name, xs=xs, ys=ys, spans=spans, skip=covered - spans.keys(),
                             merges=region.get('merges', []), **fields))
    return compiled


def read_field(engine, crop, numeric, threshold):
    # Trim plain margins so wide merged cells and narrow digits reach similar OCR heights.
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    bg = np.percentile(gray, 75)
    ink = gray < min(165, bg - 48)
    ink[:, ink.mean(axis=0) > .94] = False
    ink[ink.mean(axis=1) > .92] = False
    y, x = np.where(ink)
    if len(x) < 5 or np.ptp(y) < 3:
        return '', None, None, None, [], []
    patch = crop[max(0,y.min()-2):y.max()+3, max(0,x.min()-3):x.max()+4]
    raw, score = recognize_cell(engine, patch)
    value, decimals = normalize(raw, numeric)
    reasons, variants = [], []
    if score < threshold or value is None or (numeric and decimals is None):
        other, confidence = recognize_cell(engine, crop)
        variants.append(dict(text=other, score=confidence))
        candidate, places = normalize(other, numeric)
        if candidate != value:
            reasons.append('两次识别不一致')
        if candidate is not None and (not numeric or places is not None) and (
                confidence > score or value is None or (numeric and decimals is None)):
            value, decimals = candidate, places
        if score < threshold:
            reasons.append('OCR 置信度低')
        if value is None or (numeric and decimals is None):
            reasons.append('未读出有效数字' if numeric else '未读出文字')
    return raw, score, value, decimals, variants, reasons


def process_regions(args, source, image, out, digest, layout, corrections, engine, start):
    height, width = image.shape[:2]
    specs = compile_regions(layout, width, height)
    fixes = (corrections or {}).get('cells', {})
    unused = set(fixes)
    data = dict(source=source.name, source_sha256=digest, size=[width,height], sheets=[])
    overlay = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(overlay)
    review = []
    count = 0
    (out / 'tiles').mkdir(exist_ok=True)
    if source.resolve() != (out / f'source{source.suffix.lower()}').resolve():
        shutil.copyfile(source, out / f'source{source.suffix.lower()}')
    save_json(out / 'layout.json', layout)
    for index, spec in enumerate(specs, 1):
        name, xs, ys = spec['name'], spec['xs'], spec['ys']
        tag = f'{index:02d}'
        (out / 'cells' / tag).mkdir(parents=True, exist_ok=True)
        tile = image[ys[0]:ys[-1], xs[0]:xs[-1]]
        cv2.imencode('.png', tile)[1].tofile(str(out / 'tiles' / f'{tag}.png'))
        values = [[None]*(len(xs)-1) for _ in ys[:-1]]
        cells = []
        for r, row in enumerate(values):
            for c in range(len(row)):
                if (r,c) in spec['skip']:
                    continue
                er, ec = spec['spans'].get((r,c), (r,c))
                x0,y0,x1,y1 = xs[c],ys[r],xs[ec+1],ys[er+1]
                addr = column_name(c+1) + str(r+1)
                key = f'{name}!{addr}'
                numeric = (r,c) in spec['numbers']
                tile = image[y0:y1,x0:x1]
                relative = f'cells/{tag}/{addr}.png'
                cv2.imencode('.png', tile)[1].tofile(str(out / relative))
                draw.rectangle((x0,y0,x1-1,y1-1), outline='#F46921')
                dx = max(1,round(2*width/layout['reference_size'][0]))
                dy = max(1,round(2*height/layout['reference_size'][1]))
                inner = tile[dy:-dy,dx:-dx]
                # Quantise JPEG background noise while retaining the screenshot's fill groups.
                blue, green, red = np.percentile(inner, 65, axis=(0,1))
                fill = None
                if max(red, green, blue) - min(red, green, blue) > 12:
                    if green > red:
                        fill = '#C4E398' if green - red > 40 else '#E7F1DC'
                        if blue > green:
                            fill = '#CFDFF4' if blue - red > 34 else '#E5EDF4'
                    elif red > blue:
                        fill = '#FFF1BC' if green > 220 else '#FAD6BB'
                raw, score, value, decimals, variants, reasons = read_field(
                    engine, inner, numeric, args.confidence)
                if key in fixes:
                    unused.remove(key)
                    fixed = fixes[key]['value']
                    value, decimals = normalize('' if fixed is None else str(fixed), numeric)
                    if numeric and value is not None and decimals is None:
                        raise ValueError(f'纠错值不是数字 {key}')
                    reasons = []
                row[c] = value
                count += isinstance(value, (int,float))
                cell = dict(address=addr, row=r, column=c, bbox=[x0,y0,x1,y1], raw=raw, value=value,
                            numeric=numeric, header=(r,c) in spec['headers'], decimals=decimals, fill=fill,
                            confidence=score, alternatives=variants, crop=relative, review_reasons=reasons)
                if key in fixes:
                    cell['correction'] = fixes[key]
                if reasons:
                    review.append(dict(sheet=name, **cell))
                cells.append(cell)
        data['sheets'].append(dict(name=name, values=values, cells=cells, merges=spec['merges'],
                                   x_edges=xs, y_edges=ys, csv=f'{tag}.csv'))
        write_csv(out / f'{tag}.csv', values)
        print(f'{tag} {name}: {len(values)} x {len(values[0])}', flush=True)
    if unused:
        raise ValueError(f'纠错地址不存在或非合并首格 {sorted(unused)}')
    overlay.save(out / 'grid.png')
    data['review_count'] = len(review)
    save_json(out / 'table.json', data)
    save_json(out / 'review.json', review)
    write_csv(out / 'review.csv', [['Sheet','Cell','Raw','Value','Score','Reason','Crop']] +
              [[c['sheet'],c['address'],c['raw'],c['value'],c['confidence'],
                ' / '.join(c['review_reasons']),c['crop']] for c in review])
    backend = export_xlsx(out / 'table.json', args.xlsx_engine, args.preview)
    report = dict(source=source.name, source_sha256=digest, regions=len(specs), numeric_cells=count,
                  review_count=len(review), corrections=len(fixes), xlsx_engine=backend,
                  elapsed_seconds=round(time.time()-start,2))
    save_json(out / 'report.json', report)
    print(report, flush=True)
