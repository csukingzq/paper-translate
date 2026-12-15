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


def rules(page):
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
        if op == 're' and path['type'] == 'f' and path['fill'] and path['fill_opacity'] == 1:
            rule = Rule(box, 0, path['fill'])
        yield box, rule


def remove(page, regions, *, isolate=False):
    m = pdf.mupdf
    matrix = page.transformation_matrix
    positions = defaultdict(list)
    paths = []
    for region in regions:
        for row in region.rows:
            for g in row:
                if g.text.strip():
                    positions[int(g.x)].append((g.x, g.y))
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
    descend = isolate or any(
        rect.is_infinite or rect.is_empty or any(
            region.box.intersects(rect * matrix) for region in regions)
        for _, _, parent, bbox in page.get_xobjects() if not parent for rect in [pdf.Rect(bbox)])
    opts = pdf._make_PdfFilterOptions(sanitize=1, sopts=callback, instance_forms=int(descend))
    target = pdf._as_pdf_page(page)
    m.pdf_filter_page_contents(target.doc(), target, opts)
    return [region for i, (_,region) in enumerate(paths) if i not in callback.removed]
