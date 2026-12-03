"""Identify legacy equation glyphs drawn by font in reverse reading order."""
import copy
import re

import pymupdf

FUNCTIONS = {'sin', 'cos', 'tan', 'cot', 'exp', 'log', 'lim', 'ln', 'max', 'min', 'det', 'Rg', 'arg'}
LABEL = re.compile(r'\s*\((?:[A-Z]\.)?\d+(?:\.\d+)*[a-z]?\)\s*')


def display_regions(spans):
    """Grow a displayed relation by geometry, independent of PDF paint order."""
    boxes = [pymupdf.Rect(s['bbox']) for s in spans]
    relations = re.compile(r'[=≈≡≤≥∝]')
    allowed = re.compile(r'[\w\s+−*/^=≈≡≤≥∝−–×÷·∑∫√∞∂∇()[\]{},.′|±<>-]+')

    def math_span(s):
        text = s['text'].strip()
        if LABEL.fullmatch(text) or not allowed.fullmatch(text):
            return False
        words = re.findall(r'[^\W\d_]+', text, re.UNICODE)
        # Function applications may carry arbitrary operator names. A short
        # run in a TeX math-italic face may also encode a product such as QK.
        math_italic = re.search(r'(?:CMMI|LMMathItalic)', s['font'], re.I)
        return all(len(w) == 1 or w in FUNCTIONS or
                   re.search(r'(?<!\w)' + re.escape(w) + r'\(', text) or
                   math_italic and len(w) <= 3 for w in words)

    candidates = [i for i, span in enumerate(spans) if math_span(span)]
    regions = []
    covered = set()
    for seed in candidates:
        if seed in covered or not relations.search(spans[seed]['text']):
            continue
        group = {seed}
        pending = [seed]
        baseline = spans[seed]['origin'][1]
        em = spans[seed]['size']
        while pending:
            i = pending.pop()
            a = boxes[i]
            for j in candidates:
                if j in group or abs(spans[j]['origin'][1] - baseline) > 1.45 * em:
                    continue
                b = boxes[j]
                dx = max(a.x0-b.x1, b.x0-a.x1, 0)
                dy = max(a.y0-b.y1, b.y0-a.y1, 0)
                if dx <= 1.25 * em and dy <= .65 * em:
                    group.add(j)
                    pending.append(j)
        text = ''.join(spans[i]['text'] for i in sorted(group, key=lambda i: boxes[i].x0))
        if not re.search(r'[^\W\d_]', text) or len(re.sub(r'\s', '', text)) < 3:
            continue
        region = pymupdf.Rect(boxes[seed])
        for i in group:
            region |= boxes[i]
        # Inline expressions belong to their sentence. Reject nearby prose on
        # the same baseline and any non-member intersecting the proposed box.
        margin = pymupdf.Rect(region.x0-2.5*em, region.y0, region.x1+2.5*em, region.y1)
        if any(i not in group and not LABEL.fullmatch(s['text'])
               and (region.intersects(boxes[i]) or
                    abs(s['origin'][1]-baseline) < .55*em and margin.intersects(boxes[i]))
               for i, s in enumerate(spans)):
            continue
        regions.append(region)
        covered.update(group)
    return regions


def equation_regions(native):
    fonts = {row[3].split('+')[-1] for row in native.get_fonts()}
    if not fonts:
        return []
    spans = [span for block in native.get_text('dict', flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)['blocks']
             for line in block.get('lines', []) for span in line['spans'] if span['text'].strip()]
    displays = display_regions(spans)
    if 'Symbol' not in fonts or 'TimesNewRoman,Italic' not in fonts:
        return displays
    regions, group, prose = [], [], []

    def finish():
        has_math_font = (any(s['font'] == 'Symbol' for s in group) or
                         any('Italic' in s['font'] for s in group) and
                         any(re.search(r'[()ˆ]', s['text']) for s in group))
        if len(group) >= 4 and has_math_font:
            reverse = sum(a['origin'][0] > b['origin'][0] + 1 for a, b in zip(group, group[1:]))
            if reverse >= 2:
                box = pymupdf.Rect(group[0]['bbox'])
                for s in group[1:]:
                    box |= s['bbox']
                regions.append(box)
        group.clear()

    for span in spans:
        words = re.findall(r'[A-Za-z]{2,}', span['text'])
        is_prose = (LABEL.fullmatch(span['text']) or
                    (span['font'] != 'Symbol' and any(word not in FUNCTIONS for word in words)
                     and not ('Italic' in span['font'] and len(span['text'].strip()) <= 3)))
        if is_prose:
            finish()
            prose.append(pymupdf.Rect(span['bbox']))
        else:
            if group and abs(span['origin'][1] - group[0]['origin'][1]) > 2.4 * max(span['size'], group[0]['size']):
                finish()
            group.append(span)
    finish()
    legacy = [box for box in regions if not any((box & p).get_area() > p.get_area() * .12 for p in prose)]
    return legacy + [box for box in displays if not any(box.intersects(old) for old in legacy)]


def protect_equations(result, native):
    items = result.names.items() if isinstance(result.names, dict) else enumerate(result.names)
    formula = next((key for key, name in items if name == 'isolate_formula'), None)
    if formula is None or not result.boxes:
        return 0
    regions = equation_regions(native)
    if not regions:
        return 0
    # Reserve formula geometry. Split intersecting text boxes so prose on
    # either side cannot flow across stacked fractions during typesetting.
    template = result.boxes[0]
    for region in regions:
        new = []
        for box in result.boxes:
            outer = pymupdf.Rect(tuple(map(float, box.xyxy)))
            cut = outer & region
            if cut.is_empty or result.names[box.cls] != 'plain text':
                new.append(box)
                continue
            for rect in [(outer.x0, outer.y0, outer.x1, cut.y0),
                         (outer.x0, cut.y1, outer.x1, outer.y1),
                         (outer.x0, cut.y0, cut.x0, cut.y1),
                         (cut.x1, cut.y0, outer.x1, cut.y1)]:
                if rect[2]-rect[0] > 1 and rect[3]-rect[1] > 1:
                    part = copy.copy(box)
                    part.xyxy = rect
                    new.append(part)
        guard = copy.copy(template)
        guard.xyxy, guard.cls, guard.conf = tuple(region), formula, type(template.conf)(1.0)
        result.boxes = [guard, *new]
    return len(regions)
