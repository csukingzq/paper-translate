"""Native PDF -> editable prose with opaque, baseline-relative vector objects."""
from dataclasses import dataclass, field
from statistics import median
import re
from collections import Counter
from object_stream import rules
import unicodedata

import pymupdf as pdf


@dataclass
class Glyph:
    text: str
    x: float
    y: float
    size: float
    font: str
    rect: pdf.Rect
    locked: bool = False


@dataclass
class Vector:
    kind: str
    glyphs: list
    baseline: float
    index: int = -1
    ink: pdf.Rect = None
    rules: list = field(default_factory=list)
    mode: str = 'outline'
    png: bytes = None


@dataclass
class Region:
    kind: str
    box: pdf.Rect
    rows: list = field(default_factory=list)
    objects: list = field(default_factory=list)
    source: str = ''
    size: float = 0
    error: str = ''
    translated: str = ''
    stacked: bool = False
    segments: int = 1
    reflow: bool = False
    original_box: pdf.Rect = None
    retained: int = 0
    placements: list = field(default_factory=list)


def bounds(rects):
    result = pdf.Rect()
    for rect in rects:
        result |= rect
    return result


REFS = re.compile(r'(?:\d+\.?\s*)?(?:references(?: and notes)?|bibliography)', re.I)
APPENDIX = re.compile(r'^(?:[A-Z]\.\s+)?(?:appendix|appendices|supplementary|extra information)\b'
                      r'|^[A-Z]\.\d+\.', re.I)


def bibliography_state(previous, lines):
    lines = [t.strip() for t in lines]
    for i, text in enumerate(lines):
        following = lines[i+1] if i+1 < len(lines) else ''
        if REFS.fullmatch(text) and not following.isdigit():
            previous = True
        elif previous and (APPENDIX.match(text) or
                re.search(r'supplementary (?:material|information)', text, re.I) or
                (re.fullmatch('[A-Z]', text) and re.match('[A-Z][A-Za-z ]{5}', following))):
            previous = False
    return previous


PROSE = {'plain text', 'title', 'figure_caption', 'table_caption'}
# A reference with its own punctuation belongs to one object. For Eq. (3)
# keep the label translatable, but never split the actual number / panel.
CITATION = re.compile(r'\[(?=[^\[\]]*\d)[^\[\]]{1,75}\]|'
                      r'(?<=\s)\d+(?:\.\d+)*[a-z]?(?:\([a-z]\))?(?:[–-]\d+)?|\(\d+[a-z]?\)(?:[–-]\(\d+[a-z]?\))*')
WORD = re.compile(r'[A-Za-zÀ-ɏﬀ-ﬆ]+')
MATH = re.compile(r'CM(?:MI|SY|EX)|rtx|txsys|Math|Symbol|MT2|STIX.*(?:It|Sym)', re.I)
MARK = re.compile(r'\{M(\d+)\}')


def anchor(row, size):
    # CMEX positions the integral / radical at its upper left corner.
    if row[0].locked:
        return median([g.y for g in row] + [row[0].y+row[0].size])
    if len(row) <= 4 and ('CMEX' in row[0].font or row[0].text == '√'):
        return row[0].y + .8*size
    return row_baseline(row, size)


def row_baseline(row, size):
    # Denominators, large integral signs and raised limits can have
    # baselines closer to the preceding/following text than to their own.
    normal = [round(c.y, 2) for c in row if c.text.strip() and not c.locked
              and c.size >= .89*size and not MATH.search(c.font)]
    return Counter(normal).most_common(1)[0][0] if normal else median(c.y for c in row if c.text.strip())


def fence_groups(rows):
    """A pair of extensible TeX fences can enclose several matrix rows."""
    i = 0
    while i < len(rows):
        row = rows[i]
        first = row[0]
        if 'txex' in first.font.lower() and ord(first.text) < 32 and not ord(first.text)%2:
            for j in range(i+1, min(len(rows), i+18)):
                end = rows[j][0]
                if (first.font == end.font and ord(end.text) == ord(first.text)+1
                        and abs(first.y-end.y) < .2 and first.x < end.x):
                    row = [g for part in rows[i:j+1] for g in part]
                    for g in row:
                        g.locked = True
                    i = j
                    break
        yield row
        i += 1


def join_stacks(rows, size):
    """Join neighbouring fragments in native paint order, including
    vertically stacked fractions. Preserve each glyph's original position."""
    merged = []
    for row in fence_groups(rows):
        y = anchor(row, size)
        if merged:
            prev = merged[-1]
            last = anchor(prev, size)
            gap = row[0].x - prev[-1].rect.x1
            near = abs(y-last) <= .94*size
            # A return to the left margin starts the next line even if
            # the next numerator is raised into the previous line.
            continuation = (row[0].x >= prev[0].x-1.6*size and gap < 4*size
                            and (gap > -8*size or row[0].x > prev[0].x+2*size))
            if abs(y-last) <= .46*size and gap >= 0:
                continuation = True
            if near and continuation:
                if gap > .15*size:
                    prev.append(Glyph(' ',prev[-1].rect.x1,last,size,'',pdf.Rect()))
                prev.extend(row)
                continue
        merged.append(list(row))
    return merged


def bind_rules(region, drawings, baselines, ink):
    """Each horizontal mark needs a unique owner in a single physical row."""
    for p, rule in drawings:
        if (not ink.intersects(p + (-.1,-.1,.1,.1)) or
                not min(baselines)-region.size*.89 < p.y0 < max(baselines)+region.size*.24):
            continue
        matches = []
        for obj in region.objects:
            if obj.kind != 'math':
                continue
            left = min(g.x for g in obj.glyphs)
            right = max(g.rect.x1 for g in obj.glyphs)
            margin = .42*region.size
            if (left-margin <= p.x0 and right+margin >= p.x1 and
                    -1.39*region.size < p.y0-obj.baseline < .25*region.size):
                matches.append(obj)
        if len(matches) > 1:
            # Prefer the object whose glyphs touch the rule, not a
            # different expression one full line above or below.
            def distance(obj):
                return min(abs(g.y-p.y0) for g in obj.glyphs
                           if p.x0-margin <= g.x <= p.x1+margin) if any(
                               p.x0-margin <= g.x <= p.x1+margin for g in obj.glyphs) else float('inf')
            matches.sort(key=distance)
            if distance(matches[0])+.5 < distance(matches[1]):
                matches = matches[:1]
        if rule is None or len(matches) != 1:
            region.error = '矢量线归属不明确'
            return
        matches[0].rules.append(rule)


def tokenize(row, region):
    text = ''.join(c.text for c in row)
    baseline = row_baseline(row, region.size)
    size = region.size
    # A word in a script position (even an upright "out" or "ref") is
    # inseparable from its nucleus. Multi-letter body words delimit math.
    labels = [''] * len(row)
    for i, c in enumerate(row):
        if c.text.isspace():
            continue
        if (c.locked or abs(c.y - baseline) > size * .12 or
                (c.size < size * .85 and not (region.kind=='title' and c.text.isupper()))
                or MATH.search(c.font)
                or unicodedata.category(c.text) in ('Sm', 'Sk', 'Mn', 'Co')
                or '\u0370' <= c.text <= '\u03ff' or c.text in '˜ˆ˘˙¯∞∂'):
            labels[i] = 'math'
    for m in WORD.finditer(text):
        a, b = m.span()
        if m.group() in ('Var','log','lim','exp','sin','cos','det','max','min','arg','Norm') and (
                re.match(r'\s*[\[(]', text[b:]) or any(labels[max(0,a-2):a])):
            labels[a:b] = ['math']*(b-a)
        elif (b-a <= 4 and any(re.search('Italic|Oblique', c.font, re.I) for c in row[a:b])
                and all(re.search('Italic|Oblique|Bold', c.font, re.I) for c in row[a:b])):
            labels[a:b] = ['math']*(b-a)
        elif b-a == 1 and (not a or text[a-1] not in "’'") and (m.group() not in ('a', 'A', 'I')
                         or re.match(r'\s*[/=+×−≤≥]', text[b:]) or
                         re.search('Italic|Oblique|Bold', row[a].font, re.I)):
            labels[a] = 'math'
        elif not any(labels[a:b]):
            labels[a:b] = ['word']*(b-a)
    # A TeX accent followed by dotless i inside a word is prose.
    for m in re.finditer(r'(?<=[A-Za-z])¨ı(?=[A-Za-z])', text):
        labels[m.start():m.end()] = ['word','word']
    for m in CITATION.finditer(text):
        a, b = m.span()
        if text[a].isdigit() and not re.search(r'\b(?:(?:Fig|Tab|Sec|Eq|Ref)s?\.|(?:Figure|Table|Section|Equation)s?)\s$', text[:a]):
            continue
        if text[a]=='[' and re.match(r'\[\s*(?:e\.g\.|cf\.|see)\s*[, ]', text[a:b], re.I):
            labels[a:b] = ['ref']*(b-a)
            continue
        if text[a]=='[' and ('math' in labels[a:b] or
                            (a and text[a-1] in 'E𝔼' and not text[a-1].isspace())):
            labels[a:b] = ['math']*(b-a)
            continue
        if MATH.search(row[a].font) or (a and labels[a-1] == 'math' and text[a-1].isalpha()):
            continue
        if 'math' not in labels[a:b] or text[a] == '[':
            labels[a:b] = ['ref']*(b-a)

    chunks = []
    start = 0
    while start < len(row):
        kind = labels[start]
        end = start + 1
        if kind == 'ref':
            while end < len(row) and labels[end] == 'ref' and row[end-1].text != ']':
                end += 1
        elif kind not in ('word',):
            while end < len(row) and labels[end] not in ('word', 'ref'):
                end += 1
            if 'math' not in labels[start:end]:
                chunks.append(text[start:end])
                start = end
                continue
            # Keep inner commas, operators, delimiters and spaces. Exclude
            # unmatched outer punctuation belonging to the surrounding prose.
            a, b = start, end
            while a < b and not labels[a] and (text[a] in ' ,.:;“‘)' or
                    text[a] == '(' and text[a:b].count('(') > text[a:b].count(')')+text[a:b].count(']')):
                a += 1
            while b > a and not labels[b-1] and (text[b-1] in ' ,.:;”’-(' or
                    text[b-1] == ')' and text[a:b].count(')') > text[a:b].count('(')+text[a:b].count('[')):
                b -= 1
            chunks.append(text[start:a])
            start, end, kind = a, b, 'math'
        else:
            chunks.append(text[start])
            start += 1
            continue
        glyphs = [g for g in row[start:end] if not g.text.isspace()]
        region.objects.append(Vector(kind, glyphs, baseline))
        chunks.append('{M%d}' % len(region.objects))
        start = end
    return unicodedata.normalize('NFKC', ''.join(chunks).strip().replace('¨ı','ï'))


def native_rows(page):
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    # Text extraction can attach a combining mark to the preceding
    # character. PDF paint origins determine where its outline belongs.
    marks = {}
    for span in page.get_texttrace():
        for code, _, pos, _ in span['chars']:
            if 0 <= code <= 0x10ffff and unicodedata.combining(chr(code)):
                marks.setdefault(chr(code), []).append(pos)
    for block in page.get_text('rawdict', flags=flags)['blocks']:
        for line in block.get('lines', []):
            row = [Glyph(c['c'], *c['origin'], s['size'], s['font'], pdf.Rect(c['bbox']))
                   for s in line['spans'] for c in s['chars'] if len(c['c']) == 1]
            for g in row:
                if g.text in marks:
                    x,y = min(marks[g.text], key=lambda p: abs(p[0]-g.x)+abs(p[1]-g.y))
                    if abs(x-g.x)+abs(y-g.y) < 1.6*g.size:
                        g.x, g.y = x,y
            if row and any(c.text.strip() for c in row):
                yield row, line['dir'][0] > .99


def analyze(page, boxes, bibliography=False):
    """Assign each native row at most once. Protected zones win collisions."""
    regions = [Region(kind, pdf.Rect(box)) for kind, _, box in boxes]
    protected = [r.box for r in regions if r.kind not in PROSE]
    rows = list(native_rows(page))
    abstract = None
    refs = None
    for row, _ in rows:
        text = ''.join(c.text for c in row).strip()
        if not page.number and re.match('abstract\\b', text, re.I):
            abstract = row[0].y
        if REFS.fullmatch(text):
            refs = row[0].y
    resume_at = len(rows)
    if bibliography:
        texts = [''.join(c.text for c in row).strip() for row,_ in rows]
        for i, text in enumerate(texts):
            if not bibliography_state(True, texts[i:i+2] if re.fullmatch('[A-Z]', text) else [text]):
                resume_at = i
                break
    for i, (row, horizontal) in enumerate(rows):
        visible = [c for c in row if c.text.strip()]
        y = median(c.y for c in visible)
        size = median(c.size for c in visible)
        if len(visible) <= 4 and ('CMEX' in visible[0].font or visible[0].text == '√'):
            y = anchor(visible, size)
        center = pdf.Point((visible[0].x + visible[-1].rect.x1)/2, y - .32*size)
        if center.y < page.rect.height*.05 or center.y > page.rect.height*.94:
            continue
        if any(center in rect for rect in protected):
            continue
        candidates = [r for r in regions if r.kind in PROSE and center in r.box]
        if not candidates:
            continue
        r = min(candidates, key=lambda item: item.box.get_area())
        if (bibliography and i < resume_at) or (refs and y >= refs-1):
            continue
        if abstract and y < abstract-1 and r.kind != 'title':
            continue
        if not horizontal or page.rotation:
            r.error = '非水平文字'
        # A summation's upper limit can protrude into the preceding box.
        if any(pdf.Point(center.x, y + .3*size) in rect for rect in protected) and not WORD.search(
                ''.join(c.text for c in row)):
            continue
        r.rows.append(row)
    drawings = list(rules(page))
    # Proof end marks consist of two vertical and two horizontal strokes.
    # Keep them stationary and reserve their right margin.
    sides = [p['rect'] for p in page.get_drawings() if p['rect'].width < .05
             and 3 < p['rect'].height < 14 and p['type'] == 's']
    fixed = []
    for a in sides:
        for b in sides:
            if (abs(a.y0-b.y0)<.2 and abs(a.y1-b.y1)<.2 and abs(b.x0-a.x0-a.height)<1):
                box = pdf.Rect(a.x0,a.y0,b.x0,b.y1)+(-.3,-.3,.3,.3)
                if sum(p.tl in box and p.br in box for p,_ in drawings) == 2:
                    fixed.append(box)
    drawings = [(p,rule) for p,rule in drawings if not any(
        p.tl in box and p.br in box for box in fixed)]
    for r in regions:
        if not r.rows:
            continue
        r.size = median(c.size for row in r.rows for c in row if c.text.strip())
        joined = join_stacks(r.rows, r.size)
        r.stacked = len(joined) < len(r.rows)
        r.rows = joined
        baselines = [row_baseline(row, r.size) for row in r.rows]
        ink = bounds(c.rect for row in r.rows for c in row if c.text.strip())
        if any(b-a < r.size*.72 for a,b in zip(baselines, baselines[1:])):
            r.error = '多层或交错文字'
        r.box = pdf.Rect(min(ink.x0, r.box.x0), min(baselines)-.92*r.size,
                         max(ink.x1, r.box.x1), max(baselines)+.27*r.size) & page.rect
        for box in fixed:
            if r.box.intersects(box) and box.x0 > r.box.x1-1.8*r.size:
                r.box.x1 = box.x0-.25*r.size
        r.original_box = pdf.Rect(r.box)
        # Expand a short lead-in only into verified blank space on its
        # own baseline. Other text, paths and images are hard limits.
        if r.box.width < 4*r.size:
            edge = min(page.rect.x1, r.box.x1+2*r.size)
            for kind, rect in page.get_bboxlog():
                left,top,right,bottom = rect
                if right > r.box.x1 and top < r.box.y1 and bottom > r.box.y0:
                    edge = min(edge, left-1)
            r.box.x1 = max(r.box.x1,edge)
        r.source = ' '.join(tokenize(row, r) for row in r.rows)
        bind_rules(r, drawings, baselines, ink)
        if r.source.startswith('Abstract:'):
            r.source = r.source.removeprefix('Abstract:').strip()
            r.kind = 'abstract'
        r.source = re.sub(r'(?<=[a-z])- (?=[a-z])', '', r.source)
        if re.search(r'@|https?://|©', r.source) or not re.search(r'[a-zA-Z]{2}', r.source):
            r.rows = []
        if r.source.count('[') != r.source.count(']') or '\ufffd' in r.source:
            r.error = '引用跨区或编码异常'
    return [r for r in regions if r.rows], (bibliography and resume_at == len(rows)) or refs is not None
