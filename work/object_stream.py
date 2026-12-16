"""Filter PDF text-show and path-paint operations on a disposable page copy.

MuPDF performs text decoding, TJ advance compensation, transforms and resource
management. We only decide which original paint operations belong to an edit.
No opaque rectangle or hidden copy of the original paragraph is needed.
"""
from collections import defaultdict
from dataclasses import dataclass

import pymupdf as pdf


@dataclass
class Rule:
    rect: pdf.Rect
    width: float
    color: tuple
    mask: bool = False

    def draw(self, page):
        if self.width:
            page.draw_line(self.rect.tl, self.rect.br, width=self.width, color=self.color)
        else:
            page.draw_rect(self.rect, fill=self.color, color=None, width=0)


def rules(page, polygons=False):
    # Some TeX -> PostScript -> PDF converters stretch a 1-bit stencil
    # into a horizontal rule. Never treat a photographic image as a rule.
    for image in page.get_image_info():
        if image['colorspace'] or image['bpc'] != 1:
            continue
        box = pdf.Rect(image['bbox'])
        if 1 < box.width and 0 < box.height < 1.6:
            solid = image['width'] == image['height'] == 1
            yield box, Rule(box, 0, (0,0,0), mask=True) if solid else None
    for path in page.get_drawings():
        box = path['rect']
        if box.width <= 1 or box.height >= 1.6:
            continue
        op = path['items'][0][0] if len(path['items']) == 1 else ''
        rule = None
        if op == 'l' and path['type'] == 's' and box.height < .01 and path['color'] is not None:
            if 0 < path['width'] < 1.6 and path['stroke_opacity'] == 1 and not path['dashes'].strip(' []0'):
                rule = Rule(box, path['width'], path['color'])
        if polygons and len(path['items']) == 3 and all(i[0]=='l' for i in path['items']):
            # A filled three-sided path closes implicitly. Only accept the
            # four corners in perimeter order, never a triangle or a zigzag.
            pts = [path['items'][0][1]] + [i[2] for i in path['items']]
            if (all(a[2] == b[1] for a,b in zip(path['items'],path['items'][1:]))
                    and {tuple(p) for p in pts} == {tuple(p) for p in (box.tl,box.tr,box.br,box.bl)}
                    and all(a.x==b.x or a.y==b.y for a,b in zip(pts,pts[1:]))):
                op = 're'
        if op == 're' and path['type'] == 'f' and path['fill'] and path['fill_opacity'] == 1:
            rule = Rule(box, 0, path['fill'])
        yield box, rule


def remove(page, regions, *, isolate=False, descend_forms=False):
    m = pdf.mupdf
    matrix = page.transformation_matrix
    positions = defaultdict(list)
    paths = []
    for region in regions:
        for row in region.rows:
            for g in row:
                if g.text.strip():
                    positions[int(g.x)].append((g.x, g.y))
        paths.extend((r,region) for r in getattr(region,'emphasis',()))
        if getattr(region,'underline',None):
            paths.append((region.underline, region))
        paths.extend((r, region) for o in region.objects for r in o.rules)

    class PaintFilter(m.PdfSanitizeFilterOptions2):
        def __init__(self):
            super().__init__()
            self.use_virtual_text_filter()
            if paths or isolate:
                self.use_virtual_culler()
            self.removed = set()

        def text_filter(self, ctx, ucs, length, trm, ctm, bbox, tr, ca, CA):
            # Matrices are raw MuPDF values. Use the origin rather than
            # the font's bounding box (CMEX often spans several rows).
            px = trm.e*ctm.a + trm.f*ctm.c + ctm.e
            py = trm.e*ctm.b + trm.f*ctm.d + ctm.f
            x = px*matrix.a + py*matrix.c + matrix.e
            y = px*matrix.b + py*matrix.d + matrix.f
            return int(isolate != any(abs(gx-x) < .055 and abs(gy-y) < .055
                           for k in range(int(x)-1, int(x)+2) for gx,gy in positions.get(k, ())))

        def culler(self, ctx, bbox, kind):
            if isolate and kind == m.FZ_CULL_SHADING:
                return 1
            if kind not in (m.FZ_CULL_PATH_STROKE, m.FZ_CULL_PATH_FILL, m.FZ_CULL_IMAGE):
                return 0
            b = pdf.Rect(bbox.x0, bbox.y0, bbox.x1, bbox.y1) * matrix
            for i, (rule, _) in enumerate(paths):
                r = rule.rect
                if rule.mask != (kind == m.FZ_CULL_IMAGE):
                    continue
                if bool(rule.width) != (kind == m.FZ_CULL_PATH_STROKE):
                    continue
                if (abs(b.y0+b.y1-r.y0-r.y1) < .08 and abs(b.x0+b.x1-r.x0-r.x1) < .08
                        and abs(b.width-r.width) <= rule.width+.08
                        and abs(b.height-r.height-rule.width) < .08):
                    self.removed.add(i)
                    return int(not isolate)
            return int(isolate)

    callback = PaintFilter()
    # A nested form can have its own character/word spacing. Leave forms
    # outside the edit alone instead of rewriting them into the page state.
    descend = isolate or descend_forms or any(
        rect.is_infinite or rect.is_empty or any(
            region.box.intersects(rect * matrix) for region in regions)
        for _, _, parent, bbox in page.get_xobjects() if not parent for rect in [pdf.Rect(bbox)])
    opts = pdf._make_PdfFilterOptions(sanitize=1, sopts=callback, instance_forms=int(descend))
    target = pdf._as_pdf_page(page)
    m.pdf_filter_page_contents(target.doc(), target, opts)
    return [region for i, (_,region) in enumerate(paths) if i not in callback.removed]


def erase_complete_runs(page, regions):
    """Remove whole text-show operators on streams sensitive to sanitization.

    Measure ownership on a disposable, colour-tagged copy. The output never
    receives probe colours. Only a uniquely matched, independently
    stroked line may move with a formula. The caller must still validate
    surviving glyphs, protected ink and the final placement.
    """
    refs = page.get_contents()
    lines = [rule for r in regions for obj in r.objects for rule in obj.rules]
    if (len(refs) != 1 or
            any(getattr(r,'underline',None) or getattr(r,'emphasis',()) for r in regions) or
            any(rule.mask or not rule.width for rule in lines)):
        return False
    from pypdf.generic import ContentStream, DecodedStreamObject, FloatObject
    data = page.read_contents()
    if len(data) > 2_000_000:
        return False
    raw = DecodedStreamObject()
    raw.set_data(data)
    stream = ContentStream(raw, None, forced_encoding='bytes')
    ops = []
    for args, op in stream.operations:
        if op == b"'":
            ops.append(([], b'T*'))
            op = b'Tj'
        ops.append((args, op))
    if len(ops) >= 65535:
        return False
    tagged = []
    strokes = set()
    for i, (args, op) in enumerate(ops):
        if op in (b'"',) or (op == b'Tr' and args[0] != 0):
            return False
        if op in (b'Tj', b'TJ'):
            tagged.append(([FloatObject(v/255) for v in (79, i >> 8, i & 255)], b'rg'))
        if (lines and op == b'S' and i >= 2 and i+1 < len(ops)
                and ops[i-2][1] == b'm' and ops[i-1][1] == b'l'
                and ops[i+1][1] == b'Q'):
            # Match using the actual transformed endpoints in the probe,
            # not raw PDF distances. Q restores the stroke colour.
            strokes.add(i)
            tagged.append(([FloatObject(v/255) for v in (83, i >> 8, i & 255)], b'RG'))
        if op == b'Do':
            # A page number or watermark Form can inherit the last probe
            # colour. It is a separate stream, never a removable page run.
            tagged.extend([([], b'q'), ([FloatObject(0)], b'g'), (args,op), ([], b'Q')])
        else:
            tagged.append((args, op))
    points = defaultdict(list)
    for region in regions:
        for row in region.rows:
            for g in row:
                if g.text.strip():
                    points[int(g.x)].append((g.x, g.y))
    owners = defaultdict(set)
    with pdf.open() as probe:
        probe.insert_pdf(page.parent, from_page=page.number, to_page=page.number, links=False)
        # Reject any parser serialization which changes the untouched
        # page (including inline images and graphics state).
        if page.rect.get_area() > 2_000_000:
            return False
        def raster(p):
            return p.get_pixmap(matrix=pdf.Matrix(2,2), annots=False).samples
        stream.operations = list(ops)
        probe.update_stream(probe[0].get_contents()[0], stream.get_data())
        if raster(page) != raster(probe[0]):
            return False
        stream.operations = tagged
        probe.update_stream(probe[0].get_contents()[0], stream.get_data())
        removed = set()
        if lines:
            paths = probe[0].get_drawings()
            for rule in lines:
                matches = [p for p in paths if p['type']=='s' and len(p['items'])==1
                           and p['items'][0][0]=='l' and not p['closePath']
                           and abs(p['width']-rule.width)<.01
                           and all(abs(x-y)<.02 for x,y in zip(p['rect'],rule.rect))]
                if len(matches)!=1:
                    return False
                color = [round(c*255) for c in matches[0]['color'] or ()]
                if len(color)!=3 or color[0]!=83:
                    return False
                index = color[1]*256+color[2]
                if index not in strokes or index in removed:
                    return False
                removed.add(index)
        for span in probe[0].get_texttrace():
            color = [round(c*255) for c in span['color']]
            if len(color) != 3 or color[0] != 79:
                # Unmarked Form text stays untouched. Reject any desired
                # edit in it, even if a page run occupies the same point.
                if any(abs(gx-x)<.055 and abs(gy-y)<.055
                       for code,_,(x,y),_ in span['chars'] if not chr(code).isspace()
                       for k in range(int(x)-1,int(x)+2) for gx,gy in points.get(k, ())):
                    return False
                continue
            i = color[1]*256 + color[2]
            if i >= len(ops) or ops[i][1] not in (b'Tj', b'TJ'):
                return False
            for code, _, (x,y), _ in span['chars']:
                if chr(code).isspace():
                    continue
                owners[i].add(any(abs(gx-x)<.055 and abs(gy-y)<.055
                                  for k in range(int(x)-1,int(x)+2)
                                  for gx,gy in points.get(k, ())))
    if not owners or any(len(v)>1 for v in owners.values()):
        return False
    # Td/Tm establish subsequent positions. If a later operator depends
    # on the lost advance, the independent origin comparison rejects it.
    # End the matched path without painting it. Removing only S would
    # leave a live path that a later stroke could accidentally repaint.
    stream.operations = [([], b'n') if i in removed else op for i,op in enumerate(ops)
                         if owners.get(i) != {True}]
    buf = stream.get_data()
    ref = page.parent.get_new_xref()
    page.parent.update_object(ref, '<<>>')
    page.parent.update_stream(ref, buf)
    page.set_contents(ref)
    return True
