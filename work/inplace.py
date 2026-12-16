"""In-place recovery. Never flatten a formula to extracted Unicode text."""
import re

import numpy as np
import pymupdf as pdf

from object_layout import MARK, MATH, Region, bounds, row_baseline
from object_typeset import (Typeface, check_erasure, changed_zones, erase, gray,
                            origins, plan, render)
from object_translate import translate, valid

ENGLISH = re.compile(r'(?:\b[A-Za-z]{2,}\b[ ,]+){6}[A-Za-z]{2,}\b')


def english_left(text):
    return bool(ENGLISH.search(MARK.sub(' ',text)))


def listing_boxes(page):
    """Keep shaded, monospaced code examples intact, including indentation.
    Require a contiguous run of line backgrounds and a fixed advance
    across different letters. A plain serif paragraph is never enough."""
    from collections import Counter, defaultdict
    columns = defaultdict(list)
    for path in page.get_drawings():
        box = path['rect']
        if (path['type']=='f' and box.width>90 and 5<box.height<22 and
                path['fill'] and min(path['fill'])>.74 and min(path['fill'])<.995):
            columns[round(box.x0),round(box.x1),round(box.height)].append(box)
    trace = None
    for boxes in columns.values():
        if len(boxes)<4:
            continue
        bands = []
        for b in sorted(boxes,key=lambda r:r.y0):
            if bands and abs(bands[-1].y1-b.y0)<.5:
                bands[-1] |= b
            else:
                bands.append(pdf.Rect(b))
        for band in bands:
            if band.height<3.9*boxes[0].height:
                continue
            if trace is None:
                trace = page.get_texttrace()
            letters = [(code,round((rect[2]-rect[0])/s['size'],2))
                       for s in trace if s['size']>0 and pdf.Rect(s['bbox']).intersects(band)
                       for code,_,pos,rect in s['chars'] if 32<code<127 and pdf.Point(pos) in band]
            if len(letters)<24 or len(set(c for c,_ in letters))<10:
                continue
            if Counter(w for _,w in letters).most_common(1)[0][1]>.8*len(letters):
                yield 'listing',1,list(band+(-1,-1,1,1))


def inline_captions(page, boxes):
    """A tightly attached parenthesized reference on a prose baseline can
    be mislabelled as a display number. Keep the reference as a vector.
    """
    words = None
    for kind,score,coords in boxes:
        if kind == 'abandon':
            # Resolve contradictory labels on the same line. A lowercase
            # clause immediately introducing a display is prose, even if
            # it happens to be the first line on a page.
            b = pdf.Rect(coords)
            if (b.y0 > .07*page.rect.height and b.y1 < .92*page.rect.height
                    and any(k=='plain text' and pdf.Rect(c)==b for k,_,c in boxes)
                    and any(k=='isolate_formula' and 0 <= pdf.Rect(c).y0-b.y1 < b.height
                            and pdf.Rect(c).x0 < b.x1 and pdf.Rect(c).x1 > b.x0
                            for k,_,c in boxes)):
                line = page.get_text(clip=b+(-1,-1,1,1)).strip()
                if (re.fullmatch(r'[A-Za-z ,;:.-]+',line)
                        and len(re.findall(r'\b[a-z]{2,}\b',line)) >= 3
                        and re.search(r'\b(?:we|one|this|it|thus|hence|then|therefore)\b',line,re.I)):
                    continue
        if kind == 'formula_caption':
            b = pdf.Rect(coords)
            if words is None:
                words = page.get_text('words')
            inside = [w for w in words if pdf.Point((w[0]+w[2])/2,(w[1]+w[3])/2) in b]
            if (len(inside)==1 and re.fullmatch(r'\([A-Za-z]?\d+(?:\.\d+)*[a-z]?\)',inside[0][4])
                    and any(k=='plain text' and (b & pdf.Rect(c)).get_area()>.85*b.get_area()
                            for k,_,c in boxes)):
                w = inside[0]
                same = [v for v in words if v[5:7]==w[5:7] and v[2]<=w[0]]
                if (sum(bool(re.search('[a-z]{3}',v[4])) for v in same)>=3
                        and 0<=w[0]-max(v[2] for v in same)<.9*b.height
                        and not any(k=='isolate_formula' and pdf.Rect(c).y0<(b.y0+b.y1)/2<pdf.Rect(c).y1
                                    for k,_,c in boxes)):
                    continue
        yield kind,score,coords


def borrow_space(page, regions, zones, fonts):
    """Rescue a cramped block only inside verified whitespace. Do not let
    two neighbours claim the same space or allow ink to cross columns."""
    for r in regions:
        if r.error!='原区域空间不足' or r.kind!='plain text':
            continue
        blockers = list(zones)+[o.box for o in regions if o is not r]
        b = pdf.Rect(r.box)
        for side,delta in [('bottom',(0,0,0,1)),('right',(0,0,1,0)),('top',(0,-1,0,0))]:
            for distance in (.25,.5,1,1.5,2):
                trial = b+tuple(x*distance*r.size for x in delta)
                strip = pdf.Rect(trial)
                if side=='bottom': strip.y0=b.y1
                elif side=='right': strip.x0=b.x1
                else: strip.y1=b.y0
                if (trial not in page.rect or any(strip.intersects(z) for z in blockers)
                        or np.any(gray(page,strip,3)<235)):
                    break
                r.box,r.error = trial,''
                if plan(r,fonts[False].font):
                    r.reflow=True
                    break
                r.box=pdf.Rect(b)
            if not r.error:
                break


def slots(region):
    """Split only at conservative prose boundaries. Formula glyphs, detached
    scripts, references, and all drawing operations keep their coordinates."""
    locked = {id(g) for obj in region.objects for g in obj.glyphs}
    for row in region.rows:
        size=region.size
        base=row_baseline(row,size)
        chars=''.join(g.text if (id(g) not in locked and not g.locked
                     and abs(g.y-base)<.09*size and .89*size<=g.size<=1.12*size
                     and (not MATH.search(g.font) or g.prose_face)) else '\0' for g in row)
        for match in re.finditer(r'(?<![a-zA-Z])[a-zA-Z]+(?:[ ,;:–-]+[a-zA-Z]+)*',chars):
            text = match[0]
            if not re.search(r'\b[A-Za-z][a-z]{2,}\b',text):
                continue
            part=row[match.start():match.end()]
            visible=[g for g in part if g.text.strip()]
            if any(a.x>b.x or b.x-a.rect.x1>size for a,b in zip(visible,visible[1:])):
                continue
            box=pdf.Rect(visible[0].x+.15,base-.84*size,visible[-1].rect.x1-.15,base+.18*size)
            if box.width<1.2*size:
                continue
            piece=Region('plain text',box,[part],source=text,size=.93*size,original_box=pdf.Rect(box))
            # Reuse complete translated spans between consecutive object
            # anchors. Never ask the model to reconstruct their math.
            if region.objects and valid(region,region.translated):
                pattern=r'\{M\d+\}'
                spans=re.split(pattern,region.source)
                values=re.split(pattern,region.translated)
                aligned=[v.strip(' ,.;:，。；：') for t,v in zip(spans,values)
                         if t.strip(' ,.;:')==text]
                if len(aligned)==1 and valid(piece,aligned[0]):
                    piece.translated=aligned[0]
            yield piece


def apply_slots(page, pieces, zones, face, atlas):
    """Trial a text-only replacement. Check surviving glyph positions and
    native pixels outside the edit windows, including the spaces between."""
    doc=page.parent
    with pdf.open() as tmp:
        tmp.insert_pdf(doc,from_page=page.number,to_page=page.number,links=False)
        output=tmp[0]
        before=origins(page)
        if erase(output,pieces) or check_erasure(before,output,pieces):
            # Some sanitizers discard two paints at the same origin.
            # Retry whole text runs on a fresh page, with no path edits.
            from object_stream import erase_complete_runs
            tmp.delete_page(0)
            tmp.insert_pdf(doc,from_page=page.number,to_page=page.number,links=False)
            output=tmp[0]
            try:
                if not erase_complete_runs(output,pieces) or check_erasure(before,output,pieces):
                    return False
            except (RuntimeError,ValueError,pdf.FileDataError):
                return False
        # No stationary ink under the new text, even in a split fraction.
        if any(np.any(gray(output,r.box,4)<170) for r in pieces):
            return False
        render(output,pieces,atlas,{False:face})
        if changed_zones(page,output,zones):
            return False
        area=bounds(r.box for r in pieces)+(-5,-5,5,5)
        area &= page.rect
        old,new=(gray(p,area,4) for p in (page,output))
        if old.shape!=new.shape:
            return False
        delta=np.abs(old.astype(np.int16)-new)>70
        for r in pieces:
            b=(r.box+(-1,-.22*r.size,1,.14*r.size))*pdf.Matrix(4,4)
            x,y=(area*pdf.Matrix(4,4)).irect.tl
            delta[max(0,int(b.y0-y)):int(b.y1-y+1),max(0,int(b.x0-x)):int(b.x1-x+1)]=False
            if not re.search('[一-鿿]',output.get_text(clip=r.box+(-1,-3,1,3))):
                return False
        if delta.any():
            return False
        n=page.number
        doc.delete_page(n)
        doc.insert_pdf(tmp,start_at=n,links=False)
    return True


def repair(mono,plans,zones,atlas,translator,workers,update,audits):
    """One bounded local pass on rejected prose, without re-editing a
    committed neighbour. A partial recovery always counts as incomplete."""
    candidates=[]
    for i,(n,rs) in enumerate(plans.items()):
        for j,r in enumerate(rs):
            if (not r.error or r.kind!='plain text' or r.size<=0
                    or r.error in ('非水平文字','翻译接口请求失败') or mono[i].rotation):
                continue
            pieces=[p for p in slots(r) if p.box in mono[i].rect
                    and not any(z.intersects(p.box) for z in zones[n])]
            if pieces and len(pieces)<=24:
                candidates.append((i,n,j,r,pieces))
    pending=[p for *_,items in candidates for p in items]
    if not pending:
        return
    untranslated=[p for p in pending if not p.translated]
    try:
        translate(untranslated,translator,workers,lambda i,t:update('局部原位翻译',i,t,97,2))
    except Exception:
        if not any(p.translated for p in pending):
            return
    face=Typeface(False,''.join(p.translated for p in pending))
    face.name='PTLocal' if face.buffer else 'china-s'
    for i,n,j,r,pieces in candidates:
        ready=[p for p in pieces if not p.error and not english_left(p.translated)
               and plan(p,face.font)]
        if not ready or not apply_slots(mono[i],ready,zones[n],face,atlas):
            continue
        old=r.error
        selected={id(g) for p in ready for row in p.rows for g in row}
        locked={id(g) for obj in r.objects for g in obj.glyphs}
        excluded=selected|locked
        remaining=' '.join(''.join(g.text if id(g) not in excluded else ' ' for g in row)
                           for row in r.rows)
        r.retained=sum(len(w) for w in re.findall(r'[A-Za-z]+',remaining))
        r.error=''
        r.pinned=True
        r.placements=[]
        audits[i].setdefault('pinned',[]).append(dict(region=j,reason=old,slots=len(ready),
                                                        remaining=r.retained))
