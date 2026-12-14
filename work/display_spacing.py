"""Keep translated paragraphs clear of stationary display equations.

BabelDOC 0.7.1 can place the first baseline of a paragraph at the *top*
of an inline CMEX integral. Its Chinese glyphs then extend into the preceding
display, even when the layout boxes do not intersect. Use actual painted ink
after typesetting. Never cover or rasterize the equation.
"""
from pathlib import Path

import pymupdf as fitz


def neighbors(result):
    """Adjacent display / prose pairs in unrotated page coordinates."""
    formulas, paragraphs = [], []
    for b in result.boxes:
        label = result.names[b.cls]
        if label in ('isolate_formula', 'plain text'):
            rect = fitz.Rect(tuple(map(float, b.xyxy)))
            (formulas if label == 'isolate_formula' else paragraphs).append(rect)
    return [(f, p) for f in formulas for p in paragraphs
            if 0 <= p.y0 - f.y1 <= 16 and f.height >= 8
            and min(p.x1, f.x1) - max(p.x0, f.x0) >= 10]


def _center(r):
    return ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)


def _include_overhang(group, log, fixed, band):
    """A trailing superscript or nested subscript can hang past the column.

    Only follow adjacent paint operations with touching glyphs. A wider
    rectangular selection could pull in an independent adjacent column.
    """
    for step in (-1, 1):
        for index in list(group):
            if index + step in group or log[index][0] != 'fill-text':
                continue
            while 0 <= index + step < len(log):
                other = index + step
                kind, r = log[other]
                x, y = _center(r)
                if (other in group or other in fixed or kind != 'fill-text'
                        or not band.y0 <= y < band.y1
                        or not (band.x0 - 10 < x < band.x0 or band.x1 <= x < band.x1 + 10)
                        or not log[index][1].intersects(r)):
                    break
                group.add(other)
                index = other


def _plan(source, page, pairs, offset):
    # get_bboxlog includes a one-point margin around visible text, unlike
    # font ascenders/descenders which can be several lines high in CMEX.
    log = [(kind, fitz.Rect(rect) - (offset, 0, offset, 0))
           for kind, rect in page.get_bboxlog()]
    start = next((i for i, (_, r) in enumerate(log) if _center(r)[0] >= 0), len(log)) if offset else 0
    if offset and any(_center(r)[0] < 0 for _, r in log[start:]):
        return {}
    log = log[start:]

    def key(span, char, dx):
        x, y = char[2]
        return span['font'], char[1], round(x - dx, 1), round(y, 1)

    original = {key(span, c, 0) for span in source.get_texttrace() for c in span['chars']}
    fixed = {s['seqno'] - start for s in page.get_texttrace()
             if s['chars'] and key(s, s['chars'][0], offset) in original}
    moves = {}
    for formula, paragraph in pairs:
        anchors = [r for i, (kind, r) in enumerate(log)
                   if i in fixed and kind == 'fill-text' and not r.is_empty
                   and _center(r) in formula]
        if len(anchors) < 3:
            continue
        bottom = max(r.y1 for r in anchors)
        # Include the leading integral and any rules belonging to the text.
        # Reject ambiguous splits through glyphs or adjacent columns.
        band = paragraph + (-3, -8, 3, 0)
        group = {i for i, (kind, r) in enumerate(log)
                 if i not in fixed and _center(r) in band and _center(r)[1] >= bottom}
        _include_overhang(group, log, fixed, band)
        if (not group or group & moves.keys() or
                any(log[i][0] != 'fill-text' and not (
                    log[i][0] in ('fill-path', 'fill-imgmask', 'stroke-path')
                    and log[i][1].height <= 3 and log[i][1].width <= paragraph.width)
                    for i in group)):
            continue
        ink = fitz.Rect()
        for i in group:
            ink |= log[i][1]
        if ink.is_empty or ink.x0 < band.x0 - 12 or ink.x1 > band.x1 + 12:
            continue
        if not any(i in group and kind == 'fill-text' and r.intersects(formula)
                   and r.y0 < bottom for i, (kind, r) in enumerate(log)):
            continue
        shift = bottom + 0.75 - ink.y0
        if not 0 < shift <= 10 or ink.y1 + shift > source.rect.y1:
            continue
        swept = ink + (0, 0, 0, shift)
        if any(i not in group and r.intersects(swept)
               and not (i in fixed and _center(r) in formula)
               for i, (_, r) in enumerate(log)):
            continue
        if any(fitz.Rect(link['from']).intersects(swept) for link in source.get_links()):
            continue
        moves.update(dict.fromkeys(group, shift))
    return moves


def _shift(data, moves):
    """Accept only the pinned writer's one isolated paint per q/Q format."""
    from pypdf.generic import ContentStream, DecodedStreamObject
    if not data.startswith(b'q ') or not data.endswith(b' Q'):
        return None
    # Preserve every byte of the writer's strings and inline images. Check
    # boundaries with a PDF parser before inserting any translation matrices.
    groups = data[2:-2].split(b' Q q ')
    obj = DecodedStreamObject()
    obj.set_data(data)
    stream = ContentStream(obj, None)
    index, inside = 0, False
    for _, op in stream.operations:
        if op == b'q':
            if inside:
                return None
            inside = True
            continue
        if not inside:
            return None
        if op == b'Q':
            inside = False
            index += 1
    if inside or index != len(groups) or index <= max(moves):
        return None
    for i, shift in moves.items():
        groups[i] = f'1 0 0 1 0 {-shift:.5f} cm '.encode('ascii') + groups[i]
    return b'q ' + b' Q q '.join(groups) + b' Q', index


def _target(page, width, dual):
    if not dual:
        contents = page.get_contents()
        return contents[0] if len(contents) == 1 else None
    # Side-by-side PDFs contain two wrapper Forms, each referencing its own
    # fullpage Form. Never edit the left (original) half or a shared Form.
    forms = page.get_xobjects()
    right = {xref for xref, _, parent, rect in forms
             if not parent and abs(rect[0] - width) < .1 and abs(rect[2] - 2*width) < .1}
    ids = [xref for xref, name, parent, _ in forms if parent in right and name == 'fullpage']
    if len(ids) == 1 and sum(x == ids[0] for x, *_ in forms) == 1:
        return ids[0]


def _repair_page(source, page, pairs, dual):
    width = source.rect.width
    if (page.rotation or source.rotation or abs(page.rect.width - width * (1 + dual)) > .1
            or abs(page.rect.height - source.rect.height) > .1):
        return False
    moves = _plan(source, page, pairs, width if dual else 0)
    if not moves:
        return False
    xref = _target(page, width, dual)
    if not xref:
        return False
    doc = page.parent
    old = doc.xref_stream(xref)
    result = _shift(old, moves)
    if not result:
        return False
    data, count = result
    before = page.get_bboxlog()
    prefix = len(before) - count
    if prefix < 0 or (not dual and prefix != 0) or (dual and
            any(((r[0]+r[2])/2 >= width) != (i >= prefix) for i, (_, r) in enumerate(before))):
        return False
    # Forms, unusual paint operators and image masks can break the mapping.
    # Verify every painted item, including all unchanged items, or roll back.
    good = False
    try:
        doc.update_stream(xref, data)
        after = doc.reload_page(page).get_bboxlog()
        good = len(before) == len(after) and all(
            kind == new_kind and all(abs(a + delta - b) < .02 for a, delta, b in
                zip(rect, (0, moves.get(i-prefix, 0), 0, moves.get(i-prefix, 0)), new_rect))
            for i, ((kind, rect), (new_kind, new_rect)) in enumerate(zip(before, after)))
        return good
    finally:
        if not good:
            doc.update_stream(xref, old)


def repair(input_path, indices, layouts, path, dual):
    if not path or not layouts:
        return 0
    path = Path(path)
    temp = path.with_suffix('.spacing.tmp.pdf')
    try:
        with fitz.open(input_path) as source, fitz.open(path) as output:
            if len(output) != len(indices):
                return 0
            changed = sum(_repair_page(source[n], output[i], layouts[n], dual)
                          for i, n in enumerate(indices) if layouts.get(n))
            if not changed:
                return 0
            output.save(temp)
        temp.replace(path)
        return changed
    finally:
        temp.unlink(missing_ok=True)
