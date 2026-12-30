"""Automatic template matching for table screenshots."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import cv2
import numpy as np


def _profiles_dir():
    local = Path(__file__).with_name('profiles')
    if local.is_dir():
        return local
    return Path(sys.prefix) / 'share/table-image-ocr/profiles'


def _match_energy_board(image, profiles_dir):
    """Fast visual check for the multi-region energy board (no OCR needed)."""
    h, w = image.shape[:2]
    if abs(w / h / (976 / 1280) - 1) > .025:
        return {}
    blue, green, red = cv2.split(cv2.resize(image, (976, 1280)).astype('int16'))
    mask = (red - green > 45) & (red - blue > 35)
    rules = [(340, 662), (507, 568), (770, 976), (985, 976), (1041, 662)]
    if not all(mask[y-3:y+4, :end].mean(1).max() > .72 for y, end in rules):
        return {}
    if mask.mean() > .2:
        return {}
    profile = profiles_dir / 'energy-board.json'
    if not profile.is_file():
        return {}
    print('检测到多区能源报价表，使用 energy-board.json', flush=True)
    layout = json.loads(profile.read_text(encoding='utf-8'))
    layout.pop('match', None)
    return layout


def _run_fast_ocr(image, engine):
    """Run one fast RapidOCR pass (downscaled if max side > 1600) and return scaled boxes."""
    if engine is None:
        return [], ''
    h, w = image.shape[:2]
    max_side = max(h, w)
    scale = 1600.0 / max_side if max_side > 1600 else 1.0
    sample = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1.0 else image
    try:
        result = engine(sample, use_cls=False)
    except Exception:
        return [], ''
    boxes = []
    if result.boxes is not None and result.txts:
        inv = 1.0 / scale
        for text, box in zip(result.txts, result.boxes):
            xs = [float(pt[0]) * inv for pt in box]
            ys = [float(pt[1]) * inv for pt in box]
            boxes.append((str(text), min(xs), min(ys), max(xs), max(ys)))
    full_text = ' '.join(item[0] for item in boxes).lower()
    return boxes, full_text


def _matches_keywords(spec, full_text):
    for kw in spec.get('all_keywords', []):
        if kw.lower() not in full_text:
            return False
    any_kw = spec.get('any_keywords', [])
    if any_kw:
        if isinstance(any_kw[0], (list, tuple)):
            for group in any_kw:
                if not any(kw.lower() in full_text for kw in group):
                    return False
        else:
            min_hits = int(spec.get('min_any_matches', 1))
            hits = sum(1 for kw in any_kw if kw.lower() in full_text)
            if hits < min_hits:
                return False
    for kw in spec.get('exclude_keywords', []):
        if kw.lower() in full_text:
            return False
    return True


def _compute_dynamic_y_edges(region, boxes, x_min, x_max, w, h, ref_h):
    y_min = round(region['y_start'] * h / ref_h) if 'y_start' in region else 0
    y_max = round(region['y_end'] * h / ref_h) if 'y_end' in region else h
    start_kw = region.get('y_start_keyword', '').lower()
    end_kw = region.get('y_end_keyword', '').lower()
    if start_kw:
        for text, x0, y0, x1, _ in boxes:
            cx = (x0 + x1) / 2
            if x_min <= cx <= x_max and start_kw in text.lower():
                y_min = max(y_min, round(y0) - 4)
                break
    if end_kw:
        for text, x0, y0, x1, _ in boxes:
            cx = (x0 + x1) / 2
            if x_min <= cx <= x_max and y0 > y_min and end_kw in text.lower():
                y_max = min(y_max, round(y0) - 4)
                break

    in_region = []
    for text, x0, y0, x1, y1 in boxes:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if x_min <= cx <= x_max and y_min <= cy <= y_max:
            in_region.append((cy, y0, y1))

    if not in_region:
        if region.get('y_edges'):
            return [round(y * h / ref_h) for y in region['y_edges']]
        return [max(0, y_min), min(h, max(y_min + 8, y_max))]

    in_region.sort(key=lambda item: item[0])
    median_h = float(np.median([item[2] - item[1] for item in in_region]))
    tol = max(12.0, median_h * 0.65)

    clusters = []
    for cy, y0, y1 in in_region:
        if not clusters or cy - clusters[-1]['cy'] > tol:
            clusters.append({'cys': [cy], 'cy': cy, 'y0': y0, 'y1': y1})
        else:
            cl = clusters[-1]
            cl['cys'].append(cy)
            cl['cy'] = sum(cl['cys']) / len(cl['cys'])
            cl['y0'] = min(cl['y0'], y0)
            cl['y1'] = max(cl['y1'], y1)

    pad = max(4, round(median_h * 0.25))
    raw_edges = [max(0, round(clusters[0]['y0'] - pad))]
    for a, b in zip(clusters, clusters[1:]):
        mid = round((a['y1'] + b['y0']) / 2) if a['y1'] <= b['y0'] else round((a['cy'] + b['cy']) / 2)
        raw_edges.append(mid)
    raw_edges.append(min(h, round(clusters[-1]['y1'] + pad)))

    # Ensure every cell height >= 8px so compile_regions() never rejects it.
    edges = [raw_edges[0]]
    for y in raw_edges[1:-1]:
        if y - edges[-1] >= 8:
            edges.append(y)
    last = raw_edges[-1]
    if last - edges[-1] < 8 and len(edges) > 1:
        edges[-1] = last
    else:
        edges.append(max(edges[-1] + 8, last))
    return edges


def _resolve_dynamic_regions(layout, boxes, w, h):
    regions = layout.get('regions', [])
    if not any(r.get('dynamic_rows') for r in regions):
        return layout
    ref_w, ref_h = layout['reference_size']
    layout['reference_size'] = [w, h]
    for region in regions:
        xs = [round(x * w / ref_w) for x in region['x_edges']]
        region['x_edges'] = xs
        if region.get('dynamic_rows'):
            region['y_edges'] = _compute_dynamic_y_edges(region, boxes, xs[0], xs[-1], w, h, ref_h)
        elif region.get('y_edges'):
            region['y_edges'] = [round(y * h / ref_h) for y in region['y_edges']]
        for key in ('dynamic_rows', 'y_start', 'y_end', 'y_start_keyword', 'y_end_keyword'):
            region.pop(key, None)
    return layout


def match_template(image, engine=None) -> dict:
    """Auto-detect a layout profile by visual rules, aspect ratio, and OCR keywords."""
    profiles_dir = _profiles_dir()
    if not profiles_dir.is_dir():
        return {}

    energy = _match_energy_board(image, profiles_dir)
    if energy:
        return energy

    h, w = image.shape[:2]
    aspect = w / h
    candidates = []
    for path in sorted(profiles_dir.glob('*.json')):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        spec = data.get('match')
        if not isinstance(spec, dict):
            continue
        ar = spec.get('aspect_range')
        if ar and not (ar[0] <= aspect <= ar[1]):
            continue
        if spec.get('min_width') is not None and w < spec['min_width']:
            continue
        if spec.get('max_width') is not None and w > spec['max_width']:
            continue
        candidates.append((int(spec.get('priority', 0)), path, spec, data))

    if not candidates:
        return {}
    candidates.sort(key=lambda item: item[0], reverse=True)

    needs_ocr = any(
        spec.get('all_keywords') or spec.get('any_keywords') or spec.get('exclude_keywords')
        or any(r.get('dynamic_rows') for r in data.get('regions', []))
        for _, _, spec, data in candidates
    )
    boxes, full_text = _run_fast_ocr(image, engine) if needs_ocr else ([], '')

    for _, path, spec, data in candidates:
        if _matches_keywords(spec, full_text):
            print(f'检测到模板 {path.stem}，使用 {path.name}', flush=True)
            layout = copy.deepcopy(data)
            layout.pop('match', None)
            return _resolve_dynamic_regions(layout, boxes, w, h)
    return {}
