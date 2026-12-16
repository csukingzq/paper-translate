"""Ask local MinerU for evidence, never typeset model output as mathematics."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median
import subprocess
import tempfile

import pymupdf as pdf

import object_layout as layout
from mineru_host import VERSION
from object_stream import rules

# Suspect PDF encodings, not a character substitution table. Never replace a
# thorn or a fraction simply because it looks unusual in an English sentence.
SUSPECT = re.compile(r'[\x00-\x1f�]|(?<=[A-Za-z0-9)}])(?:[þðÞ¼½¾]|1⁄[24])|[þðÞ](?=[a-zA-Z0-9α-ωΑ-Ω])')
WORD = re.compile(r"[A-Za-z]{2,}|(?<!\w)[aA](?!\w)")
INTRO = re.compile(r'\b(?:Eqs?\.|[Ee]quations?)\s*\(\d+')
SPACE = re.compile(r'[^a-z0-9]', re.I)


@dataclass
class Candidate:
    page: int
    box: pdf.Rect
    raw: str
    region: layout.Region
    row: int = -1
    start: int = 0
    end: int = 0
    result: str = ''
    action: str = '保留原文'


def segments(region, n, strokes=()):
    """Find loose operators between prose words, expanding to whole objects."""
    if region.error not in ('', '矢量线归属不明确', '引用跨区或编码异常'):
        return
    if not region.error and not SUSPECT.search(region.source) and '{' not in layout.MARK.sub('',region.source):
        return
    protected = {id(g) for o in region.objects for g in o.glyphs}
    for j, row in enumerate(region.rows):
        raw = ''.join(g.text for g in row)
        covered = [id(g) in protected for g in row]
        groups = [m.span() for m in re.finditer(r'\{[^{}]{1,148}\}',raw)]
        stops = [(m.start(), m.end()) for m in WORD.finditer(raw)
                 if not any(a<=m.start()<b for a,b in groups)
                 and not any(covered[m.start():m.end()])
                 and not (m.group().isupper() and
                          (raw[m.end():m.end()+1] == 'þ' or raw[max(0,m.start()-1):m.start()] == 'þ'))]
        stops += [(a,b) for a,b,_ in layout.url_spans(row)]
        last = 0
        for left,right in sorted(stops)+[(len(raw),len(raw))]:
            a,b = last,left
            last = max(right,last)
            while a < b and raw[a] in ' ,.;:':
                a += 1
            while b > a and raw[b-1] in ' ,.;:':
                b -= 1
            if a >= b:
                continue
            # Do not consume a neighbouring reference or a prose bracket.
            compact = re.search(r'\b[A-Z]{2,}þ[A-Z]{2,}\b',raw[a:b])
            if compact and not SUSPECT.search(raw[a:b][:compact.start()]+raw[a:b][compact.end():]):
                a,b = a+compact.start(), a+compact.end()
            ref = re.search(r'\s+\[[0-9, –-]+\]$',raw[a:b])
            if ref:
                b = a + ref.start()
            token = raw[a:b]
            loose = any(not covered[m.start()] for m in SUSPECT.finditer(raw,a,b))
            literal_math = ('{' in token and '}' in token and not all(covered[a:b])
                            and re.search(r'[=+×/<>∑∫]',token))
            detached = (region.error=='矢量线归属不明确' and any(covered[a:b]) and any(
                row[a].x-.5*region.size <= stroke.x0 < row[b-1].rect.x1
                and 0 < layout.row_baseline(row, region.size)-stroke.y0 < 1.2*region.size
                for stroke in strokes))
            if not (loose or literal_math or detached):
                continue
            if len(token) > 150 or not re.search(r'[A-Za-z0-9]',token):
                continue
            glyphs = [g for g in row[a:b] if g.text.strip()]
            base = layout.row_baseline(row, region.size)
            size = region.size
            box = pdf.Rect(min(g.x for g in glyphs)-.12*size, base-1.12*size,
                           max(g.rect.x1 for g in glyphs)+.10*size, base+.27*size)
            yield Candidate(n,box,token,region,j,a,b)


def confirmed(token, reading):
    """Use visual content to confirm math without trusting predicted LaTeX."""
    if not reading or len(reading)>max(90, 15*len(token)):
        return False
    numbers = re.findall('[0-9]+',token)
    if numbers != re.findall('[0-9]+',reading):
        return False
    if '¼' in token and token.count('¼') != reading.count('='):
        return False
    if 'þ' in token and token.count('þ') != reading.count('+'):
        return False
    anchors = re.findall('[A-Z]',token)
    seen = iter(reading)
    if not all(c in seen for c in anchors):
        return False
    return bool(re.search(r'[+=×≃≈∼~±]|\\(?:times|overline|bar|sim|approx|theta|phi|cdot|pm|leq|geq|mathbf)',reading))


def recover_intros(page, boxes, previous):
    """Recover prose introducing equations only above a display or in a layout gap."""
    if previous or page.rotation or page.number == 0 or not re.search(r'\b(?:Eqs?\.|[Ee]quations?)', page.get_text()):
        return
    native = list(layout.native_rows(page))
    regions = [layout.Region(k,pdf.Rect(b)) for k,_,b in boxes]
    excluded,_ = layout.bibliography_rows(native,regions,page.rect,previous)
    list(layout.row_records(native))
    for i,(row,horizontal) in enumerate(native):
        raw = ''.join(g.text for g in row).strip()
        if i in excluded or not horizontal or not INTRO.search(raw) or len(WORD.findall(raw)) < 3:
            continue
        size = median(g.size for g in row)
        y = layout.row_baseline(row,size)
        if not .06*page.rect.height < y < .93*page.rect.height:
            continue
        center = pdf.Point((row[0].x+row[-1].rect.x1)/2,y-.32*size)
        hits = [r for r in regions if center in r.box]
        if hits and (not any(r.kind=='isolate_formula' for r in hits) or
                     any(r.kind not in ('isolate_formula','plain text') for r in hits)):
            continue
        rows = [row]
        if not hits and i+1<len(native) and i+1 not in excluded:
            nxt,h = native[i+1]
            if (h and abs(nxt[0].x-row[0].x)<size and .8*size<nxt[0].y-y<1.5*size
                    and re.fullmatch(r'[a-z][a-z ,:;.]{3,50}', ''.join(g.text for g in nxt))):
                rows.append(nxt)
        text = ' '.join(''.join(g.text for g in line) for line in rows)
        if re.search(r'[^A-Za-z0-9 (),.:;\-]',text):
            continue
        box = pdf.Rect(row[0].x-.3, y-.94*size,max(g.rect.x1 for line in rows for g in line)+.3,
                       rows[-1][0].y+.29*size)
        if any(box.intersects(r.box) and (r.kind not in ('isolate_formula','plain text')
               or (r.kind=='isolate_formula' and (box.y0>r.box.y0+size or box.y1>r.box.y1-size*.6)))
               for r in regions):
            continue
        r = layout.Region('plain text',box,rows,size=size,original_box=pdf.Rect(box))
        r.source = ' '.join(layout.tokenize(line,r) for line in rows)
        yield Candidate(page.number,box,text,r)


def recognize(home,cache,source,items,update):
    """Hash rendered input, isolate the model and cache successful crops only."""
    from mineru_cli import local_environment
    folder = Path(cache)/('vision-'+VERSION+'-1')
    folder.mkdir(parents=True,exist_ok=True)
    groups = defaultdict(list)
    hits = 0
    with tempfile.TemporaryDirectory() as path:
        tmp = Path(path)
        for c in items:
            scale = min(6,1800/max(c.box.width,1),500/max(c.box.height,1))
            clip = c.box & source[c.page].rect
            if clip.is_empty or not 0 < scale <= 6:
                continue
            pix = source[c.page].get_pixmap(matrix=pdf.Matrix(scale,scale),clip=clip,annots=False)
            content = pix.tobytes('png')
            key = sha256(content).hexdigest()
            dest = folder/(key+'.json')
            if dest.is_file():
                try:
                    result = json.loads(dest.read_text(encoding='utf-8'))
                    if isinstance(result,str) and result:
                        hits += 1
                        c.result = result
                        continue
                except (ValueError,OSError):
                    pass
            if key not in groups:
                (tmp/f'{len(groups)}.png').write_bytes(content)
            groups[key].append(c)
        if groups:
            python,env = local_environment(home)
            update('MinerU 本机视觉检查',0,len(groups),16,4)
            with tempfile.TemporaryFile() as log:
                subprocess.run([str(python),'-B',str(Path(__file__).with_name('vision_host.py')),
                                str(tmp),str(len(groups))],env=env,stdout=log,stderr=log,
                               timeout=300+12*len(groups),check=True)
            for i,(key,group) in enumerate(groups.items()):
                result = json.loads((tmp/f'{i}.json').read_text(encoding='utf-8'))
                if result:
                    (folder/(key+'.json')).write_text(json.dumps(result),encoding='utf-8')
                    for c in group:
                        c.result = result
            update('MinerU 本机视觉检查',len(groups),len(groups),16,4)
    return hits


def rebuild(page, region, candidates, *, local=False):
    by_row = defaultdict(list)
    protected = {id(g) for o in region.objects for g in o.glyphs}
    guarded = set()
    for c in candidates:
        if not confirmed(c.raw,c.result) and not (
                region.error=='矢量线归属不明确'
                and all(g.text.isspace() or id(g) in protected
                        for g in region.rows[c.row][c.start:c.end])
                and not SUSPECT.search(c.raw) and c.result
                and SPACE.sub('',c.raw) == SPACE.sub('',c.result)):
            # The recognition is not reliable enough to interpret the
            # expression. Freeze its literal native paints as one opaque
            # object instead. Never move a disputed path or a citation.
            if (not local or region.error or not c.result or
                    len(c.raw) > 100 or any(ch in c.raw for ch in '[]@') or
                    not any(g.text.strip() for g in region.rows[c.row][c.start:c.end])):
                region.error = region.error or '可疑符号未通过视觉核对'
                return
            guarded.add(id(c))
        by_row[c.row].append((c.start,c.end,'math'))
    # Re-tokenize from the publisher's glyphs. No recognized text reaches
    # the translator or the rendered page.
    region.objects = []
    region.error = ''
    parts = []
    for j,row in enumerate(region.rows):
        spans = sorted(by_row[j]+list(layout.url_spans(row)))
        parts.append(layout.tokenize(row,region,spans))
    region.source = re.sub(r'(?<=[a-z])- (?=[a-z])', '', ' '.join(parts))
    if region.kind=='abstract':
        region.source = region.source.removeprefix('Abstract:').strip()
    if region.source.count('[')!=region.source.count(']') or '\ufffd' in region.source:
        region.error = '引用跨区或编码异常'
        return
    bases = [layout.row_baseline(row, region.size) for row in region.rows]
    ink = layout.bounds(g.rect for row in region.rows for g in row if g.text.strip())
    ink.y0 = min(ink.y0, min(bases)-1.12*region.size)
    layout.bind_rules(region, rules(page,polygons=True),bases,ink,above=1.12)
    if not region.error:
        region.local_guards = len(guarded)
        for c in candidates:
            c.action = '局部保留原字形' if id(c) in guarded else '保留原始矢量'


def insert_intro(c,regions,zones):
    if not c.result or SPACE.sub('',c.raw).lower()!=SPACE.sub('',c.result).lower():
        return
    if any(r.box.intersects(c.box) for r in regions):
        return
    # Subtract the confirmed text rectangle, keeping all neighbouring ink
    # protected, including any equation label at the side.
    keep = []
    for z in zones:
        # Keep Python precision here: MuPDF's intersection casts to
        # float32 and can leave a subpixel overlap with the prose.
        cut = pdf.Rect(max(z.x0,c.box.x0), max(z.y0,c.box.y0),
                       min(z.x1,c.box.x1), min(z.y1,c.box.y1))
        if cut.is_empty:
            keep.append(z)
            continue
        keep.extend(part for part in (
            pdf.Rect(z.x0,z.y0,z.x1,cut.y0), pdf.Rect(z.x0,cut.y1,z.x1,z.y1),
            pdf.Rect(z.x0,cut.y0,cut.x0,cut.y1), pdf.Rect(cut.x1,cut.y0,z.x1,cut.y1))
                    if not part.is_empty)
    zones[:] = keep
    regions.append(c.region)
    c.action='原位恢复引导句'


class VisualRepair:
    def __init__(self,home,cache):
        self.home,self.cache = home,cache
        self.items = []
        self.hits = 0
        self.status = 'idle'
        self.failure = ''
        self.links = []

    def inspect(self,page,boxes,bibliography):
        self.items.extend(recover_intros(page, boxes, bibliography))

    def review(self,page,row,regions):
        """Only admit prose in a clear gap. Recognition must agree verbatim."""
        raw = ''.join(g.text for g in row).strip()
        if (page.rotation or not page.number or len(WORD.findall(raw))<6
                or not re.fullmatch(r"[A-Za-z ,.;:'()\-]+",raw)
                or not re.search(r'\b(?:the|and|for|with|of|are|was|that)\b',raw,re.I)):
            return
        size = median(g.size for g in row)
        y = layout.row_baseline(row,size)
        box = pdf.Rect(row[0].x-.2, y-.94*size, max(g.rect.x1 for g in row)+.2,y+.29*size)
        if (box.y0<.08*page.rect.height or box.y1>.91*page.rect.height
                or any(r.box.intersects(box) for r in regions)
                or any(c.page==page.number and c.box.intersects(box) for c in self.items)):
            return
        r = layout.Region('plain text',box,[row],size=size,original_box=pdf.Rect(box))
        r.source = layout.tokenize(row,r)
        self.items.append(Candidate(page.number,box,raw,r))

    def repair(self,source,plans,zones,update):
        groups = defaultdict(list)
        for n,rs in plans.items():
            for r in rs:
                if any(re.search('https?://',''.join(g.text for g in row)) for row in r.rows):
                    self.links.append((n,r))
                ambiguous = ([box for box,rule in rules(source[n]) if rule is None]
                             if r.error=='矢量线归属不明确' else ())
                for c in segments(r,n,ambiguous):
                    groups[id(r)].append(c)
                    self.items.append(c)
        if not self.items:
            return
        try:
            self.hits = recognize(self.home,self.cache,source,self.items,update)
            self.status = 'ok'
        except (OSError,RuntimeError,subprocess.SubprocessError,ValueError) as exc:
            self.failure = type(exc).__name__
            self.status = 'unavailable'
        for group in groups.values():
            c = group[0]
            rebuild(source[c.page],c.region,group,local=True)
        for c in self.items:
            if c.row<0:
                insert_intro(c,plans[c.page],zones[c.page])

    def report(self):
        events = []
        for c in self.items:
            action = '保留原文' if c.region.error else c.action
            events.append(dict(page=c.page+1,area=[round(x,1) for x in c.box],action=action,
                               kind='text' if c.row<0 else 'symbol', recognized=bool(c.result)))
        guarded = sum(e['action']=='局部保留原字形' for e in events)
        rejected = guarded + sum(e['action']=='保留原文' for e in events)
        return dict(version=VERSION,failure=self.failure,status='partial' if rejected and self.status=='ok' else self.status,
                    localGuards=guarded,candidates=len(events),cacheHits=self.hits,accepted=len(events)-rejected,
                    recoveredText=sum(e['action']=='原位恢复引导句' for e in events),
                    protectedUrlRegions=[n+1 for n,r in self.links if not r.error],events=events)
