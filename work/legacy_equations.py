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


def missed_displays(result, native):
    """Recover numbered displays when the model found only their caption.

    An aligned continuation may start with '=', and a multiline expression
    may have its number halfway between rows. Bound the search by neighboring
    layout blocks in the same column, then check the native text layer.
    """
    boxes = [(result.names[b.cls], pymupdf.Rect(tuple(map(float, b.xyxy))))
             for b in result.boxes]
    labels = [r for kind, r in boxes if kind == 'formula_caption']
    if not labels:
        return []
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    lines = [line for block in native.get_text('dict', flags=flags)['blocks']
             for line in block.get('lines', [])]
    recovered = []
    for label in labels:
        center = (label.y0 + label.y1) / 2
        if not any(LABEL.fullmatch(''.join(s['text'] for s in line['spans']))
                   and label.intersects(line['bbox']) for line in lines):
            continue
        # Infer the left edge from full lines ending at this number's margin.
        nearby = [r for kind, r in boxes if kind == 'plain text'
                  and abs(r.x1 - label.x1) < 16 and r.width > 80]
        if not nearby:
            continue
        left = min(nearby, key=lambda r: min(abs(r.y0-center), abs(r.y1-center))).x0 - 4
        top, bottom = center - 4*label.height, center + 4*label.height
        for kind, r in boxes:
            if kind == 'formula_caption' or r.x1 <= left or r.x0 >= label.x0:
                continue
            if r.y1 <= center:
                top = max(top, r.y1)
            elif r.y0 >= center:
                bottom = min(bottom, r.y0)
            else:
                # Already detected, or a caption in a figure/table/paragraph.
                top = bottom
                break
        if bottom - top < label.height:
            continue
        spans = [s for line in lines for s in line['spans'] if s['text'].strip()
                 and top < s['origin'][1] < bottom
                 and left < s['origin'][0] < label.x0 - 2]
        text = ' '.join(s['text'] for s in spans)
        if (not re.search(r'[=≈≡≤≥∝]', text) or not re.search(r'[^\W\d_]', text)
                or any(w not in FUNCTIONS for w in re.findall(r'[a-zA-Z]{3,}', text))
                or re.search(r'[一-龥]', text)):
            continue
        region = pymupdf.Rect()
        for s in spans:
            region |= pymupdf.Rect(s['bbox'])
        # Font metrics for extensible braces and integrals can be too tall
        # or too short. Reserve the whole free vertical band, excluding labels.
        region = pymupdf.Rect(region.x0 - 1, top, min(region.x1 + 1, label.x0 - 1), bottom)
        if (region.y0 <= center <= region.y1 and region.width > label.height
                and not any(region.intersects(old) for old in recovered)):
            recovered.append(region)
    return recovered


def protect_equations(result, native):
    items = result.names.items() if isinstance(result.names, dict) else enumerate(result.names)
    formula = next((key for key, name in items if name == 'isolate_formula'), None)
    if formula is None or not result.boxes:
        return 0
    # A limit like i=1 under a large product is itself a short relation.
    # Do not give a fragment priority over a complete detector prediction.
    existing = [pymupdf.Rect(tuple(map(float, b.xyxy))) for b in result.boxes if b.cls == formula]
    recovered = missed_displays(result, native)
    regions = recovered + [r for r in equation_regions(native)
               if not any(r.intersects(box) for box in recovered)
               if not any(e.height > 2 * r.height and
                          (r & e).get_area() > .8 * r.get_area() for e in existing)]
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
