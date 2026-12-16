"""Extract only the selected outlines, never a rectangular slice of a page.

MuPDF's SVG device emits a local font path plus a transform for each glyph.
Match by native origin, then use only those paths to make a self-contained
PDF Form. This avoids embedding adjacent letters and hidden copies of prose.
"""
import re
from html import unescape

import pymupdf as pdf

from object_layout import bounds


class Outlines:
    def __init__(self, page):
        svg = page.get_svg_image(text_as_path=True)
        self.frame = page.rect
        self.paths = dict(re.findall(r'<path id="(font_\w+)" d="([^"]+)"/?>', svg))
        self.glyphs = {}
        # The text device can expose one painted glyph as several Unicode
        # characters. Only a traced no-paint continuation may share its path.
        self.clusters = {}
        for span in page.get_texttrace():
            key = None
            for code,gid,(x,y),_ in span['chars']:
                if not 0 <= code <= 0x10ffff:
                    key = None
                    continue
                pos = (round(x,2), round(y,2), span['font'])
                if gid >= 0:
                    key = pos
                    first = chr(code)
                elif gid == -1 and key == pos:
                    self.clusters[key] = self.clusters.get(key,first)+chr(code)
        for char, ref, transform, fill in re.findall(
                r'<use data-text="([^"]*)" [^>]*?href="#(font_\w+)" transform="matrix\(([^)]+)\)"([^>]*)/>', svg):
            matrix = [float(x) for x in transform.split(',')]
            if len(matrix) != 6 or ref not in self.paths:
                continue
            x, y = matrix[-2:]
            color = re.search(r'fill="(#[0-9A-Fa-f]{6})"', fill)
            paint = color[1] if color else '#000000'
            key = round(x, 2), round(y, 2)
            self.glyphs.setdefault(key, []).append(
                (unescape(char), f'<path d="{self.paths[ref]}" transform="matrix({transform})" fill="{paint}"/>'))

    def extract(self, obj, atlas):
        parts = []
        skip = 0
        for j,glyph in enumerate(obj.glyphs):
            if skip:
                skip -= 1
                continue
            cluster = self.clusters.get((round(glyph.x,2),round(glyph.y,2),glyph.font))
            if cluster:
                group = obj.glyphs[j:j+len(cluster)]
                if (''.join(g.text for g in group) == cluster and
                        all(g.font == glyph.font and g.rect.width < .01 and
                            abs(g.x-glyph.rect.x1) < .04 and abs(g.y-glyph.y) < .04
                            for g in group[1:])):
                    skip = len(cluster)-1
            choices = self.glyphs.get((round(glyph.x, 2), round(glyph.y, 2)), [])
            if not choices:
                choices = [value for (x,y), group in self.glyphs.items()
                           if abs(x-glyph.x) < .025 and abs(y-glyph.y) < .025 for value in group]
            if len(choices) > 1:
                choices = [c for c in choices if c[0] == glyph.text]
            if len(choices) != 1:
                raise ValueError('字形缺失或重叠')
            parts.append(choices[0][1])
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.frame.width}" '
               f'height="{self.frame.height}">' + ''.join(parts) + '</svg>')
        with pdf.open('svg', svg.encode()) as paths, pdf.open('pdf', paths.convert_to_pdf()) as vector:
            rectangles = [pdf.Rect(rect) for kind,rect in vector[0].get_bboxlog() if kind == 'fill-path']
            ink = bounds(rectangles)
            if len(rectangles) != len(parts) or ink.is_empty or ink not in self.frame:
                raise ValueError('字形轮廓不完整')
            for rule in obj.rules:
                rule.draw(vector[0])
                radius = max(rule.width/2, .05)
                ink |= rule.rect + (-radius, -radius, radius, radius)
            obj.index = len(atlas)
            obj.ink = ink + (-.08,-.08,.08,.08)
            atlas.insert_pdf(vector)


def isolate(page, obj, atlas):
    """Keep the original PDF paints for an object the outline device missed."""
    from types import SimpleNamespace
    import numpy as np
    from object_stream import remove

    with pdf.open() as doc:
        doc.insert_pdf(page.parent, from_page=page.number, to_page=page.number,
                       annots=False, links=False)
        fragment = doc[0]
        selected = SimpleNamespace(rows=[obj.glyphs], objects=[obj])
        if remove(fragment, [selected], isolate=True):
            raise ValueError('矢量线缺失')
        origins = [pos for s in fragment.get_texttrace() for _,_,pos,_ in s['chars']]
        if len(origins) != len(obj.glyphs) or not all(
                any(abs(x-g.x)+abs(y-g.y) < .14 for x,y in origins) for g in obj.glyphs):
            raise ValueError('独立对象的字形校验失败')
        clip = bounds(pdf.Rect(b) for _,b in fragment.get_bboxlog()) & fragment.rect
        if clip.is_empty or clip.get_area() > 100_000:
            raise ValueError('独立对象边界异常')
        zoom = 5
        pix = fragment.get_pixmap(clip=clip, matrix=pdf.Matrix(zoom,zoom), alpha=True)
        alpha = np.frombuffer(pix.samples, np.uint8).reshape(pix.height,pix.width,pix.n)[:,:,-1]
        y,x = np.nonzero(alpha)
        if not len(x):
            raise ValueError('独立对象为空')
        obj.ink = pdf.Rect((pix.x+x.min()-1)/zoom, (pix.y+y.min()-1)/zoom,
                            (pix.x+x.max()+2)/zoom, (pix.y+y.max()+2)/zoom)
        obj.index = len(atlas)
        obj.mode = 'form'
        atlas.insert_pdf(doc)


def bitmap(obj, atlas):
    """Render only an already isolated formula at 600 dpi, never its neighbours."""
    if obj.ink.get_area() > 65_000:
        raise ValueError('对象过大')
    pix = atlas[obj.index].get_pixmap(clip=obj.ink, dpi=600, alpha=True)
    return pix.tobytes('png')
