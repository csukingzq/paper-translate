"""Measure, fit and verify whole regions before committing any change."""
from collections import Counter
from io import BytesIO
from functools import lru_cache
from itertools import groupby
from pathlib import Path
import re

import numpy as np
import pymupdf as pdf

from object_layout import MARK, Vector

TOKEN = re.compile(r'\{M\d+\}|[A-Za-z0-9]+(?:[./-][A-Za-z0-9]+)*|.')
CLOSE = '，、。；：！？）】》”’.,;:!?)'
OPEN = '（【《“‘('


class Typeface:
    def __init__(self, bold, text):
        weight = 'Bold' if bold else 'Regular'
        file = Path.home() / '.cache/babeldoc/fonts' / f'SourceHanSerifCN-{weight}.ttf'
        self.name = 'PT' + weight if file.exists() else 'china-s'
        self.buffer = None
        if file.exists() and text:
            from fontTools import subset
            from fontTools.ttLib import TTFont
            with TTFont(file) as tt, BytesIO() as out:
                selection = subset.Subsetter()
                selection.populate(text=text+' ')
                selection.subset(tt)
                tt.save(out)
                self.buffer = out.getvalue()
        self.font = pdf.Font(fontbuffer=self.buffer) if self.buffer else pdf.Font('china-s')


@lru_cache(maxsize=1)
def latin_font():
    return pdf.Font('tiro')


def text_runs(text, font):
    """Use the same widths and glyphs when measuring and drawing names."""
    for native, chars in groupby(text, lambda c: bool(font.has_glyph(ord(c)))):
        yield ''.join(chars), font if native else latin_font()


def plan(region, font, factors=(1, .97, .94, .91, .88, .85, .82, .79, .76)):
    """Every unit has an advance and two distances from the baseline."""
    region.placements.clear()
    size = region.size
    tokens = []
    for part in TOKEN.findall(region.translated):
        match = MARK.fullmatch(part)
        if match:
            obj = region.objects[int(match[1])-1]
            tokens.append((obj, obj.ink.width + .28*size, obj.baseline-obj.ink.y0,
                           obj.ink.y1-obj.baseline))
        else:
            width = 0
            for text, face in text_runs(part, font):
                if face is not font and not all(face.has_glyph(ord(c)) for c in text):
                    region.error = '缺少译文字形'
                    return
                width += face.text_length(text, fontsize=size)
            tokens.append((part, width, .86*size, .19*size))
    for factor in factors:
        lines = []
        width = region.box.width / factor
        line, used = [], 0
        for token in tokens:
            if line and used + token[1] > width:
                move = []
                if len(line)>1 and (token[0] in tuple(CLOSE) or line[-1][0] in tuple(OPEN)):
                    move = [line.pop()]
                lines.append(line)
                line, used = move, sum(t[1] for t in move)
            if line or token[0] != ' ':
                line.append(token)
                used += token[1]
        if line:
            lines.append(line)
        if not lines or any(sum(t[1] for t in line)>width for line in lines):
            continue
        metrics = [(max(t[2] for t in line), max(t[3] for t in line)) for line in lines]
        free = region.box.height/factor - sum(a+b for a,b in metrics)
        if free < .085*size*(len(lines)-1):
            continue
        gap = min(size*.26, free/max(1,len(lines)-1))
        y = region.box.y0 + min(.065*size, (free-gap*(len(lines)-1))/2)*factor
        for line,(above,below) in zip(lines,metrics):
            x = region.box.x0
            y += above*factor
            for part, advance, _, _ in line:
                if isinstance(part, Vector):
                    dest = pdf.Rect(0,0,part.ink.width*factor,part.ink.height*factor)
                    dest += (x+.14*size*factor, y-(part.baseline-part.ink.y0)*factor)*2
                    region.placements.append((part, dest, factor))
                elif region.placements and isinstance(region.placements[-1][0], str) and region.placements[-1][1][1] == y:
                    string, point, scale = region.placements[-1]
                    region.placements[-1] = (string + part, point, scale)
                else:
                    region.placements.append((part,(x,y),factor))
                x += advance*factor
            y += (below+gap)*factor
        return y + below*factor
    region.error = '原区域空间不足'


def fit_column(group, fonts):
    """Try a common scale for a consecutive run of body paragraphs.

    Prefer original anchors. Only borrow vertical space when doing so improves
    the worst scale or rescues a block that could not fit. Never cross a
    heading, protected zone or column boundary.
    """
    if len(group) < 2 or any(r.error not in ('', '原区域空间不足') for r in group):
        return
    old = [(pdf.Rect(r.box), list(r.placements), r.error) for r in group]
    worst = min(r.placements[0][2] if r.placements else 0 for r in group)
    bottom = group[-1].box.y1
    for factor in (1, .97, .94, .91, .88, .85, .82, .79, .76):
        if factor <= worst:
            break
        top = group[0].box.y0
        for r in group:
            r.error = ''
            r.box.y0, r.box.y1 = top, bottom
            end = plan(r, fonts[False].font, (factor,))
            if not end:
                break
            r.box.y1 = end
            top = end + .31*r.size
        else:
            for r in group:
                r.reflow = True
            return
    for r, state in zip(group, old):
        r.box, r.placements, r.error = state


def share_space(regions, fonts, zones):
    group = []
    for r in sorted(regions, key=lambda r: r.box.y0):
        if group:
            a = group[-1]
            gap = r.box.y0-a.box.y1
            seam = pdf.Rect(a.box.x0, a.box.y1-.2, a.box.x1, r.box.y0+.2)
            if (r.kind != 'plain text' or abs(a.size-r.size) > .1*r.size
                    or abs(a.box.x0-r.box.x0) > .25*r.size
                    or abs(a.box.x1-r.box.x1) > .25*r.size
                    or not 0 <= gap < .65*r.size or any(seam.intersects(z) for z in zones)):
                fit_column(group, fonts)
                group = []
        if r.kind == 'plain text':
            group.append(r)
    fit_column(group, fonts)


def erase(page, regions, *, descend_forms=False):
    from object_stream import remove
    return remove(page, regions, descend_forms=descend_forms)


def clear_overhangs(page, ready, regions, zones, fonts=None):
    """Measure surviving ink after erasure. A detector box can include
    whitespace or clip the bottom of a denominator. Move the translation
    only when the space below it is unoccupied."""
    # A stationary formula inside a rejected paragraph is absent from the
    # display zones. Its limits can extend beyond the detected paragraph.
    # Use native extents only to select neighbours, then measure real ink.
    replaced = {id(r) for r in ready}
    stationary = []
    for other in regions:
        if id(other) in replaced:
            continue
        area = pdf.Rect(other.box)
        for line in other.rows:
            for g in line:
                if g.text.strip():
                    area |= g.rect
        if area.y1 > other.box.y1:
            stationary.append((other.box,area))
    for r in ready:
        box, size = r.box, r.size
        shift = 0
        for z in zones:
            if not (z.y0 < box.y0 < z.y1 < box.y0 + .5*size and z.height > size
                    and (z & box).width > .5*size):
                continue
            clip = pdf.Rect(max(box.x0,z.x0), box.y0-size, min(box.x1,z.x1), z.y1+.2*size)
            pix = page.get_pixmap(clip=clip, matrix=pdf.Matrix(4,4),
                                  colorspace=pdf.csGRAY, annots=False)
            pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
            ys = np.nonzero(pixels < 170)[0]
            if ys.size:
                shift = max(shift, (pix.y+int(ys.max())+1)/4 + .13*size - box.y0)
        for parent, ink in stationary:
            if (parent.y1 > box.y0+.35*size or ink.y1 < box.y0-.18*size
                    or ink.y1 > box.y0+size or min(ink.x1,box.x1) <= max(ink.x0,box.x0)):
                continue
            band = pdf.Rect(max(ink.x0,box.x0),box.y0-size,
                            min(ink.x1,box.x1),min(ink.y1+.12*size,box.y0+size))
            pix = page.get_pixmap(clip=band, matrix=pdf.Matrix(4,4),
                                  colorspace=pdf.csGRAY, annots=False)
            ys = np.flatnonzero(np.frombuffer(pix.samples,np.uint8)<170)
            if ys.size:
                bottom = (pix.y+int(ys[-1])//pix.width+1)/4
                shift = max(shift,bottom+.16*size-box.y0)
        if not shift:
            continue
        extra = pdf.Rect(box.x0, box.y1, box.x1, box.y1+shift+.12*size)
        if (extra not in page.rect or any(extra.intersects(z) for z in zones)
                or any(extra.intersects(other.box) for other in regions if other is not r)
                or np.any(gray(page, extra) < 230)):
            # A neighbour blocks moving the entire box. Refit inside the
            # remaining space, without disturbing other paragraphs.
            if fonts and shift < box.height:
                from dataclasses import replace
                trial = replace(r,box=box+(0,shift,0,0),placements=[])
                if plan(trial,fonts[r.kind=='title'].font):
                    r.box,r.placements,r.reflow = trial.box,trial.placements,True
            continue
        delta = (0, shift, 0, shift)
        r.box = box + delta
        r.placements = [(item, p+delta if isinstance(item, Vector) else (p[0],p[1]+shift), scale)
                        for item,p,scale in r.placements]
        r.reflow = True


def render(page, regions, atlas, fonts):
    for r in regions:
        face = fonts[r.kind == 'title']
        if face.buffer:
            page.insert_font(fontname=face.name, fontbuffer=face.buffer)
        for item, where, scale in r.placements:
            if isinstance(item, Vector):
                if item.mode == 'bitmap':
                    page.insert_image(where, stream=item.png, keep_proportion=False)
                else:
                    page.show_pdf_page(where, atlas, item.index, clip=item.ink)
            else:
                x, y = where
                if r.underline and where == r.placements[0][1]:
                    prefix = re.match(r'[^。！？：]{2,40}[。：]', item)
                    if prefix:
                        size = r.size*scale
                        width = sum(f.text_length(t, fontsize=size)
                                    for t,f in text_runs(prefix[0],face.font))
                        page.draw_line((x,y+.14*size),(x+width,y+.14*size),
                                       color=r.underline.color,width=.035*size)
                for text, font in text_runs(item, face.font):
                    name = face.name
                    if font is not face.font:
                        name = 'PTLatin'
                        page.insert_font(fontname=name, fontbuffer=font.buffer)
                    page.insert_text((x, y), text, fontsize=r.size*scale, fontname=name)
                    x += font.text_length(text, fontsize=r.size*scale)


def origins(page):
    """Ignore white space and tolerate serialization noise in text matrices."""
    return Counter((ch[0], round(ch[2][0],1), round(ch[2][1],1))
                   for span in page.get_texttrace() for ch in span['chars']
                   if not chr(ch[0]).isspace())


def check_erasure(before, after, regions):
    left = origins(after)
    # Compare counts near original positions with a small spatial tolerance.
    editable = [(c.x,c.y) for r in regions for row in r.rows for c in row if c.text.strip()]
    positions = {(round(x+dx,1), round(y+dy,1)) for x,y in editable
                 for dx in (-.1,0,.1) for dy in (-.1,0,.1)}
    errors = []
    for (code,x,y), count in (before-left).items():
        if (x,y) not in positions and not any((code,x2,y2) in left
               for x2 in (x,round(x+.1,1),round(x-.1,1)) for y2 in (y,round(y+.1,1),round(y-.1,1))):
            errors.append((x,y))
    for code,x,y in left:
        if (x,y) in positions:
            errors.append((x,y))
    return errors


def gray(page, clip=None, zoom=2):
    pix = page.get_pixmap(matrix=pdf.Matrix(zoom,zoom), colorspace=pdf.csGRAY, clip=clip, annots=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height,pix.width)


def same_ink(a,b):
    """Compare in both directions, allowing a single antialiasing pixel.
    A missing small script can be negligible in total mass, so check
    spatial residuals locally as well as the aggregate."""
    mass=float((255-a).sum())
    if mass<1 or abs(float((255-b).sum())/mass-1)>.13:
        return False
    h,w=map(max,zip(a.shape,b.shape))
    if not h or not w or any(abs(i-j)>2 for i,j in zip(a.shape,b.shape)):
        return False
    def mask(img):
        return np.pad(img<190,((0,h-img.shape[0]),(0,w-img.shape[1])))
    left,right=mask(a),mask(b)
    for source,target in ((left,right),(right,left)):
        pad=np.pad(target,1)
        covered=np.logical_or.reduce([pad[i:i+h,j:j+w] for i in range(3) for j in range(3)])
        diff=source & ~covered
        if diff.sum()>max(4,.012*source.sum()):
            return False
        if diff.sum()>4:
            # Test local windows so a long expression cannot hide a lost exponent.
            y,x=np.nonzero(diff)
            if max(Counter(zip(y//12,x//12)).values())>5:
                return False
    return True


def check_vectors(page, regions, atlas):
    """Check actual ink at each destination, including superscripts."""
    for r in regions:
        for item, rect, scale in r.placements:
            if not isinstance(item, Vector):
                continue
            # Rasterize on the very same subpixel grid as the destination.
            transform = pdf.Matrix(4*scale, 0, 0, 4*scale,
                                   4*(rect.x0-item.ink.x0*scale),
                                   4*(rect.y0-item.ink.y0*scale))
            pix = atlas[item.index].get_pixmap(matrix=transform, colorspace=pdf.csGRAY,
                                               clip=item.ink, annots=False)
            original = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height,pix.width)
            actual = gray(page, rect, 4)
            if not same_ink(original,actual):
                yield r, item


def changed_zones(original, output, zones):
    """Tolerate minor reserialization noise, reject changed protected ink."""
    changed = []
    for zone in zones:
        inner = (zone & original.rect) + (1, 1, -1, -1)
        if inner.is_empty:
            continue
        # Thin strokes can change antialiasing when a PDF stream is
        # serialized. Confirm borderline differences at higher resolution.
        for zoom in (2, 4):
            a = gray(original, inner, zoom).astype(np.int16)
            b = gray(output, inner, zoom)
            if np.abs(a-b).sum() <= max(255, .015*(255-a).sum()):
                break
        else:
            changed.append(zone)
    return changed
