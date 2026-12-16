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
    prose_face: bool = False
    row_id: int = -1
    link_end: int = 0
    citation_end: int = 0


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
    local_guards: int = 0
    placements: list = field(default_factory=list)
    pinned: bool = False
    underline: object = None
    emphasis: list = field(default_factory=list)


def bounds(rects):
    result = pdf.Rect()
    for rect in rects:
        result |= rect
    return result


REFS = re.compile(r'(?:\d+\.?\s*)?(?:references(?: and (?:notes|links))?|bibliography)', re.I)
APPENDIX = re.compile(r'^(?:[A-Z]\.\s+)?(?:appendix|appendices|supplementary|extra information)\b'
                      r'|^[A-Z]\.\d+\.', re.I)


INTRO = re.compile(r'(?:1\.?\s*)?introduction', re.I)
ENTRY = re.compile(r'^(?:\[(\d{1,3})\]|(\d{1,3})\.?(?=\s+[A-Z]\.))')
PUBLICATION = re.compile(r'\b(?:18|19|20)\d{2}\b|doi\.org/|arXiv:\d')


def reference_start(lines):
    """Numbered lists without a heading need publication evidence. A
    single in-text citation or a numbered procedure is insufficient."""
    labels = []
    for i, line in enumerate(lines):
        match = ENTRY.match(line)
        if match:
            labels.append((i, int(match[1] or match[2]), bool(match[1])))
    for (i, n, bracket), (j, m, other) in zip(labels, labels[1:]):
        if not (n >= 1 and n+1 == m and bracket == other and j-i <= 24):
            continue
        first = ' '.join(lines[i:j])
        tail = ' '.join(lines[j:j+14])
        if (PUBLICATION.search(first) and PUBLICATION.search(tail)
                and re.search(r'[A-Z][a-z]{2,}', first)
                and re.search(r'\b[A-Z]\.|,\s+[A-Z]|et al\.', first)):
            return i
    return None


def reference_heading(lines, i):
    """Do not let a table header or a running header latch following pages."""
    text = lines[i]
    if not REFS.fullmatch(text):
        return False
    tail = [t for t in lines[i+1:i+13] if t]
    if not tail:
        return text != text.lower()
    if re.fullmatch(r"[0-9]{1,6}", tail[0]):
        # Line-numbered manuscripts often put the margin counter between
        # the heading and the first entry. A TOC has different numbers.
        return (text != text.lower() and
                any(t == str(int(tail[0])+1) for t in tail[1:]) and
                bool(PUBLICATION.search(' '.join(lines[i+1:i+28]))))
    if text == text.lower():
        return bool(ENTRY.match(tail[0]) or reference_start(tail) is not None or
                    (PUBLICATION.search(tail[0]) and re.search(r',\s*[A-Z]', tail[0])))
    return True


def leaves_bibliography(text, following):
    # A standalone author initial is common in letter-spaced lists.
    # A section transition needs an explicit heading, not a capitalized name.
    if ENTRY.match(text):
        return False
    if INTRO.fullmatch(text) or APPENDIX.match(text):
        return True
    return bool(re.fullmatch('[A-Z]', text) and APPENDIX.match(following))


def bibliography_state(previous, lines):
    lines = [t.strip() for t in lines]
    start = reference_start(lines) if not previous else None
    for i, text in enumerate(lines):
        following = lines[i+1] if i+1 < len(lines) else ''
        if i == start or reference_heading(lines, i):
            previous = True
        elif previous and leaves_bibliography(text, following):
            previous = False
    return previous


PROSE = {'plain text', 'title', 'figure_caption', 'table_caption'}
# A reference with its own punctuation belongs to one object. For Eq. (3)
# keep the label translatable, but never split the actual number / panel.
CITATION = re.compile(r'\[(?=[^\[\]]*\d)[^\[\]]{1,75}\]|'
                      r'\([A-Za-z]\d+(?:\.\d+)*\)|(?<=\s)\d+(?:\.\d+)*[a-z]?(?:\([a-z]\))?(?:[–-]\d+)?|\(\d+[a-z]?\)(?:[–-]\(\d+[a-z]?\))*')
WORD = re.compile(r'[A-Za-zÀ-ɏﬀ-ﬆ]+')
MATH = re.compile(r'CM(?:MI|SY|EX)|MTEX|esint|rtx|NewTXMI|txsys|Math|Symbol|MT2|STIX.*(?:It|Sym)', re.I)
MARK = re.compile(r'\{M(\d+)\}')


def anchor(row, size):
    # CMEX positions the integral / radical at its upper left corner.
    if row[0].locked:
        return median([g.y for g in row] + [row[0].y+row[0].size])
    if len(row) <= 4 and (re.search('CMEX|MTEX|esint',row[0].font,re.I) or row[0].text == '√'):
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


def ordered_fragments(rows, size):
    """Old equation editors paint an inline object by font, often right
    to left. Regroup only short, overlapping fragments on one baseline."""
    def short(row):
        return (len(row) <= 6 and not any(g.locked for g in row)
                and not re.search('[A-Za-z]{3}', ''.join(
                    g.text for g in row if g.size > .85*size)))

    i = 0
    while i < len(rows):
        j = i
        base = None
        while j < len(rows) and short(rows[j]):
            row = rows[j]
            y = median(g.y for g in row if g.text.strip())
            normal = any(.85*size < g.size < 1.2*size for g in row)
            if (abs(y-(base if base is not None else rows[i][0].y))
                    > (.66 if normal and base is not None else 1.32)*size):
                break
            if normal and base is None:
                base = y
            j += 1
        group = rows[i:j]
        if (len(group) >= 5 and sum(a[0].x > b[0].x for a,b in zip(group,group[1:])) >= 2
                and any(unicodedata.category(g.text) == 'Co' for row in group for g in row)):
            glyphs = sorted((g for row in group for g in row if g.text.strip()), key=lambda g:g.x)
            if all(b.x-a.rect.x1 < 2*size for a,b in zip(glyphs,glyphs[1:])):
                for g in glyphs:
                    g.locked = g.text not in ',.;:'
                yield glyphs
                i = j
                continue
        yield from rows[i:max(i+1,j)]
        i = max(i+1,j)


def attached_limits(rows,size):
    """An underbrace and its label can be painted between two runs on
    the same baseline. Require both the return and horizontal containment."""
    i=0
    while i<len(rows):
        row=rows[i]
        i+=1
        if i<len(rows) and re.search(r'CMEX|MTEX|txex',rows[i][0].font,re.I):
            base=row_baseline(row,size)
            right=row[-1].rect.x1
            for j in range(i,min(i+10,len(rows))):
                group=rows[j]
                if (j>i and abs(group[0].y-base)<.1*size and
                        abs(group[0].x-right)<.32*size and len(group)>3):
                    extra=[g for part in rows[i:j] for g in part]
                    if (any(g.size<.84*size for g in extra) and
                            max(g.rect.x1 for g in extra)>right-.5*size):
                        for g in extra:
                            g.locked=True
                        row=row+extra+group
                        i=j+1
                    break
                if any(g.x<row[0].x or g.rect.x1>right+.3*size or
                       not .2*size < abs(g.y-base) < 1.95*size or
                       (g.size>.85*size and not MATH.search(g.font))
                       for g in group if g.text.strip()):
                    break
        yield row


def join_stacks(rows, size):
    """Join neighbouring fragments in native paint order, including
    vertically stacked fractions. Preserve each glyph's original position."""
    merged = []
    for row in ordered_fragments(list(fence_groups(list(attached_limits(rows,size)))), size):
        y = anchor(row, size)
        if merged:
            prev = merged[-1]
            last = anchor(prev, size)
            gap = row[0].x - prev[-1].rect.x1
            near = abs(y-last) <= .94*size
            # Some publishers paint a vector arrow and its superscript as
            # a separate tiny row above the nucleus. Require horizontal
            # overlap with the last math glyph, not just a close baseline.
            if (not near and 0 < last-y <= 1.25*size and len(row) <= 4
                    and all(g.size <= .82*size for g in row)
                    and MATH.search(prev[-1].font)
                    and prev[-1].x-.35*size <= row[0].x < prev[-1].rect.x1
                    and row[-1].rect.x1 <= prev[-1].rect.x1+size):
                near = True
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


def heading_rule(region, line, baseline):
    """A short, underlined run-in heading must align with both endpoints
    of a prose prefix. No formula glyphs or script baselines are allowed."""
    if not region.rows or not .05 < (line.y0-baseline)/region.size < .44:
        return False
    first = [g for g in region.rows[0] if g.text.strip() and g.x < line.x1-.2]
    if (not first or abs(first[0].x-line.x0)>.7 or abs(first[-1].rect.x1-line.x1)>.7
            or first[-1].text not in '.:' or any(abs(g.y-baseline)>.4 for g in first)):
        return False
    protected = {id(g) for o in region.objects for g in o.glyphs}
    label = re.match(r'^\([a-zA-Z]\)', ''.join(g.text for g in first))
    if any(id(g) in protected or g.locked for g in first[3 if label else 0:]):
        return False
    prefix = ''.join(g.text for g in region.rows[0] if g.x<line.x1-.2)
    return len(re.findall(r'[A-Za-z]{3,}',prefix))>=2


def prose_underline(region, line, baselines):
    """Accept an emphasis line only if both ends coincide with one
    ordinary word, with no attached scripts, vertical stacks or symbols."""
    locked={id(g) for o in region.objects for g in o.glyphs}
    for row,base in zip(region.rows,baselines):
        if not .055*region.size < line.y0-base < .23*region.size:
            continue
        for m in re.finditer(r'\b[a-zA-Z]{5,}\b',''.join(g.text for g in row)):
            part=row[m.start():m.end()]
            if (abs(part[0].x-line.x0)<.35 and abs(part[-1].rect.x1-line.x1)<.35 and
                    all(abs(g.y-base)<.1 and not g.locked and id(g) not in locked
                        and not MATH.search(g.font) for g in part) and
                    not any(line.x0<g.x<line.x1 and 0 < g.y-line.y0<region.size
                            and g.size<.86*region.size for g in row)):
                return True
    return False


def bind_rules(region, drawings, baselines, ink, above=.89):
    """Each horizontal mark needs a unique owner in a single physical row."""
    region.underline = None
    region.emphasis.clear()
    for p, rule in drawings:
        # Compare a painted rule at its centre, not its upper edge.
        # A stretched stencil at the cap height can straddle the cutoff.
        if (not ink.intersects(p + (-.1,-.1,.1,.1)) or
                not min(baselines)-region.size*above < (p.y0+p.y1)/2 < max(baselines)+region.size*.24):
            continue
        if rule and not region.underline and heading_rule(region,p,baselines[0]):
            region.underline = rule
            continue
        matches = []
        for obj in region.objects:
            if obj.kind != 'math':
                continue
            left = min(g.x for g in obj.glyphs)
            right = max(g.rect.x1 for g in obj.glyphs)
            margin = .42*region.size
            # A fraction inside a subscript may sit below the baseline.
            # Require small glyphs on both sides of that exact bar.
            scripts = [g for g in obj.glyphs if p.x0 <= (g.x+g.rect.x1)/2 <= p.x1
                       and g.size < .87*region.size]
            fraction = (any(g.y < p.y0 for g in scripts)
                        and any(g.y > p.y1+.15*region.size for g in scripts))
            extension = any(g.locked and re.search('CMEX|MTEX|txex',g.font,re.I)
                            and abs(g.y-p.y1)<.1*region.size for g in obj.glyphs)
            below = .66 if fraction or extension else .25
            if (left-margin <= p.x0 and right+margin >= p.x1 and
                    -1.39*region.size < p.y0-obj.baseline < below*region.size):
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
        if not matches and rule and prose_underline(region,p,baselines):
            region.emphasis.append(rule)
            continue
        if rule is None or len(matches) != 1:
            region.error = '矢量线归属不明确'
            return
        matches[0].rules.append(rule)


def prose_fonts(rows):
    """Prefer observed word runs over a vendor's 'Math' font name."""
    counts = Counter()
    for row, horizontal in rows:
        if not horizontal:
            continue
        text = ''.join(g.text for g in row)
        for match in re.finditer(r'\b[a-z]{4,}\b', text):
            faces = {c.font for c in row[match.start():match.end()]}
            if len(faces) == 1:
                counts[faces.pop()] += 1
    return {font for font, count in counts.items() if count >= 10 and MATH.search(font)}


def tokenize(row, region, protect=()):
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
                or (MATH.search(c.font) and not c.prose_face)
                or re.search(r'(?:Pi\d+|[-_]ent\d+)$', c.font, re.I)
                or unicodedata.decomposition(c.text).startswith(('<sub>', '<super>'))
                or unicodedata.category(c.text) in ('Sm', 'Sk', 'Mn', 'Co') or ord(c.text) == 127
                or '\u2190' <= c.text <= '\u21ff' or '\u0370' <= c.text <= '\u03ff' or c.text in '˜ˆ˘˙¯∞∂⟨⟩'):
            labels[i] = 'math'
    for m in WORD.finditer(text):
        a, b = m.span()
        # Article/pronoun exceptions do not apply to a nucleus with an
        # attached script. Publishers can encode I₂ as plain I + shifted 2,
        # or combine a variable and its alphabetic index in one word.
        attached = (a+1<len(row) and not row[a+1].text.isspace()
                    and row[a+1].x-row[a].rect.x1 < .25*size
                    and (unicodedata.decomposition(row[a+1].text).startswith(('<sub>', '<super>'))
                         or (row[a+1].size < .86*row[a].size
                             and abs(row[a+1].y-row[a].y)>.09*size
                             and row[a+1].text.isalnum())))
        if attached and b-a<=5:
            labels[a:b] = ['math']*(b-a)
        elif m.group() in ('Var','log','lim','exp','sin','cos','det','max','min','arg','Norm') and (
                re.match(r'\s*[\[(]', text[b:]) or any(labels[max(0,a-2):a])):
            labels[a:b] = ['math']*(b-a)
        elif (b-a <= 4 and any(re.search('Italic|Oblique', c.font, re.I) for c in row[a:b])
                and all(re.search('Italic|Oblique|Bold', c.font, re.I) for c in row[a:b])
                and not (b-a>1 and all(c.prose_face for c in row[a:b]))):
            labels[a:b] = ['math']*(b-a)
        elif b-a == 1 and (not a or text[a-1] not in "’'") and (m.group() not in ('a', 'A', 'I')
                         or re.match(r'\s*[/=+×−≤≥]', text[b:]) or
                         re.search('Ital|Oblique|Bold', row[a].font, re.I)):
            labels[a] = 'math'
        elif not any(labels[a:b]):
            labels[a:b] = ['word']*(b-a)
    # A citation can wrap after the figure label. Do not let the math
    # immediately before it consume the opening bracket.
    if re.search(r'\[(?:Figs?|Eqs?|Tables?|Refs?)\.?\s+[^\]]*$', text, re.I):
        labels[text.rindex('[')] = 'word'
    # A TeX accent followed by dotless i inside a word is prose.
    for m in re.finditer(r'(?<=[A-Za-z])[¨´]ı(?=[A-Za-z])', text):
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
        if (MATH.search(row[a].font) and not row[a].prose_face) or (a and labels[a-1] == 'math' and text[a-1].isalpha()):
            continue
        if 'math' not in labels[a:b] or text[a] == '[':
            labels[a:b] = ['ref']*(b-a)

    # Keep bracketed variables and units intact when the nucleus or
    # subscript would otherwise consume only one of the delimiters.
    for m in re.finditer(r'\[[^\s\[\]]{1,20}\]', text):
        a,b = m.span()
        if 'ref' not in labels[a:b] and ('math' in labels[a:b] or
                (a and 'math' in labels[max(0,a-2):a]) or
                (b < len(labels) and labels[b] == 'math')):
            labels[a:b] = ['math'] * (b-a)
    # Some legacy encodings use punctuation as the ligature or dash
    # between two parts of a name. Keep the publisher's glyphs as a unit.
    for m in re.finditer(r'\b[A-Za-z]{2,}[{}"][A-Za-z]{2,}\b', text):
        if any(g.prose_face for g in row[m.start():m.end()]):
            labels[m.start():m.end()] = ['math'] * len(m[0])
    # Set notation can span a line break. Keep braces out of the
    # translator's placeholder grammar, including incomplete numeric sets.
    for m in re.finditer(r'(?:\{\s*)?(?:\(\d+[a-z]?\)\s*,\s*)*\(\d+[a-z]?\)(?:\s*,|\s*\}(?:\s*[–−-]\s*\(\d+\))?)?', text):
        if '{' in m[0] or '}' in m[0]:
            labels[m.start():m.end()] = ['math'] * len(m[0])
    # Keep both physical pieces of a wrapped reference opaque. A closing
    # bracket is often painted by the math font on the following line.
    protect = list(protect)
    for i,g in enumerate(row):
        if g.citation_end and not any(a<g.citation_end and b>i for a,b,_ in protect):
            protect.append((i,g.citation_end,'ref'))
    # In older TeX documents an accent is a separate paint overlapping
    # the next letter. Preserve the entire name as one original outline.
    for match in re.finditer(r"[A-Za-z]*(?:[¨ˇ´][A-Za-z]+)+",text):
        a,b = match.span()
        if (sum(c.isalpha() for c in match[0]) < 3 or
                any(a<end and start<b for start,end,_ in protect)):
            continue
        accents = [i for i in range(a,b) if not text[i].isalpha()]
        if not all(g.font==row[a].font and abs(g.size-size)<.12*size and
                   not MATH.search(g.font) for g in row[a:b]):
            continue
        if all(abs(row[i].x-row[i+1].x)<.36*size
               and abs(row[i].y-row[i+1].y)<.52*size
               and row[i].font == row[i+1].font for i in accents):
            protect.append((a,b,'ref'))
    # Explicit spans have independent boundaries, even next to another formula.
    for a, b, kind in protect:
        labels[a:b] = [kind]*(b-a)
    boundary = {a for a, _, _ in protect}
    chunks = []
    start = 0
    while start < len(row):
        kind = labels[start]
        end = start + 1
        span = next((v for v in protect if v[0] == start), None)
        if span:
            _, end, kind = span
        elif kind == 'ref':
            while end < len(row) and end not in boundary and labels[end] == 'ref' and row[end-1].text != ']':
                end += 1
        elif kind not in ('word',):
            while end < len(row) and end not in boundary and labels[end] not in ('word', 'ref'):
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
    return unicodedata.normalize('NFKC', ''.join(chunks).strip().replace('¨ı','ï').replace('´ı','í'))


def native_rows(page):
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    # Text extraction can attach a combining mark to the preceding
    # character. PDF paint origins determine where its outline belongs.
    marks = {}
    encoded_ink = set()
    for span in page.get_texttrace():
        for code, _, pos, _ in span['chars']:
            # A malformed CMap may decode a painted fence or integral as
            # a space/control. Only override it at a traced, unmapped glyph.
            if code == 0xfffd:
                encoded_ink.add((round(pos[0],2),round(pos[1],2)))
            if 0 <= code <= 0x10ffff and unicodedata.combining(chr(code)):
                marks.setdefault(chr(code), []).append(pos)
    for block in page.get_text('rawdict', flags=flags)['blocks']:
        for line in block.get('lines', []):
            row = [Glyph(c['c'], *c['origin'], s['size'], s['font'], pdf.Rect(c['bbox']))
                   for s in line['spans'] for c in s['chars'] if len(c['c']) == 1]
            for g in row:
                if g.text.isspace() and (round(g.x,2),round(g.y,2)) in encoded_ink:
                    g.text = '\ue000'
                    g.locked = True
                if g.text in marks:
                    x,y = min(marks[g.text], key=lambda p: abs(p[0]-g.x)+abs(p[1]-g.y))
                    if abs(x-g.x)+abs(y-g.y) < 1.6*g.size:
                        g.x, g.y = x,y
            if row and any(c.text.strip() for c in row):
                yield row, line['dir'][0] > .99


def bibliography_rows(rows, regions, page, previous):
    """Find the bibliography in reading order, including split columns."""
    texts = [''.join(g.text for g in row).strip() for row, _ in rows]
    if not previous and not any(REFS.fullmatch(t) or ENTRY.match(t) for t in texts):
        return set(), False
    section = previous if hasattr(previous, "matches") else None
    previous = bool(previous)
    width = page.width
    blocks = [r.box for r in regions if r.kind in ('plain text', 'reference')
              and .23*width < r.box.width < .51*width]
    gaps = [(min(a.y1,b.y1)-max(a.y0,b.y0), (a.x1+b.x0)/2)
            for a in blocks for b in blocks if a.x1 < b.x0]
    overlap, gutter = max(gaps, default=(0, 0))
    def position(i):
        g = rows[i][0][0]
        return (overlap > 0 and g.x >= gutter, g.y)
    order = sorted(range(len(rows)), key=position)
    ordered = [texts[i] for i in order]
    # Running headers can repeat "References" above the conclusion.
    headings = [j for j,i in enumerate(order) if (reference_heading(ordered, j) or
                    (REFS.fullmatch(texts[i]) and any(
                        r.kind == 'title' and pdf.Point(rows[i][0][0].x, rows[i][0][0].y) in r.box
                        for r in regions)))
                and not any(r.kind in ('table','figure','abandon') and
                            pdf.Point(rows[i][0][0].x, rows[i][0][0].y) in r.box for r in regions)
                and .05*page.height < position(i)[1] < .94*page.height]
    if section is not None:
        headings = [j for j,i in enumerate(order) if REFS.fullmatch(texts[i])
                    and section.matches(rows[i][0][0])]
    start = headings[0] if headings else reference_start(ordered)
    if start is None and not previous:
        return set(), False
    # A bibliography spanning the bottom of both columns may have
    # ordinary prose above it on the right. Keep that prose editable.
    split = None
    if start is not None and overlap > 0:
        row = rows[order[start]][0]
        if row[0].x < gutter < row[-1].rect.x1:
            split = row[0].y
        elif row[0].x < gutter:
            first = next((position(i)[1] for i in order[start:] if not position(i)[0]
                          and ENTRY.match(texts[i])), None)
            right = next((position(i)[1] for i in order[start:] if position(i)[0]
                          and ENTRY.match(texts[i])), None)
            if first and right and abs(first-right) < 2*row[0].size:
                split = min(first,right) - row[0].size
                # Label alignment alone does not establish a shared start.
                # The right column may begin with the tail of the last
                # citation on the left, before the next numbered item.
                right_rows = [i for i in order[start:] if position(i)[0]]
                entry = next(j for j,i in enumerate(right_rows) if ENTRY.match(texts[i]))
                label = rows[right_rows[entry]][0][0]
                top = label.y
                for i in reversed(right_rows[:entry]):
                    g = rows[i][0][0]
                    if top-g.y>1.65*label.size or g.x<label.x+.45*label.size:
                        break
                    top = g.y
                split = min(split,top-.35*label.size)
    excluded = set()
    for j,i in enumerate(order):
        if j == start or j in headings:
            previous = True
        elif previous:
            if split is not None and position(i)[0] and position(i)[1] < split:
                continue
            text = texts[i]
            following = ordered[j+1] if j+1 < len(order) else ''
            previous = not leaves_bibliography(text, following)
        if previous:
            excluded.add(i)
    return excluded, previous


def mark_wrapped_citations(rows):
    """Protect complete numeric citations crossing a physical newline."""
    for first, second in zip(rows,rows[1:]):
        left = ''.join(g.text for g in first)
        right = ''.join(g.text for g in second)
        start = re.search(r'\[\s*\d+[,:;\s][^\[\]]{0,75}$',left)
        end = re.match(r'[^\[\]]{0,75}\]',right)
        if start and end and not LINK.search(start[0]+end[0]):
            first[start.start()].citation_end = len(first)
            second[0].citation_end = end.end()


def fixed_frames(page, drawings):
    """Closed, empty edge decorations are obstacles, not fraction bars.
    PDF generators can paint all four sides as independent stencil images.
    """
    sides = [p['rect'] for p in page.get_drawings() if p['rect'].width < .05
             and 3 < p['rect'].height < 14 and p['type'] == 's']
    sides.extend(pdf.Rect(i['bbox']) for i in page.get_image_info()
                 if not i['colorspace'] and i['bpc']==1 and i['width']==i['height']==1
                 and 0<pdf.Rect(i['bbox']).width<1.6 and 3<pdf.Rect(i['bbox']).height<14)
    for a in sides:
        for b in sides:
            if abs(a.y0-b.y0)>.25 or abs(a.y1-b.y1)>.25 or abs(b.x1-a.x0-a.height)>1:
                continue
            box = pdf.Rect(a.x0,a.y0,b.x1,b.y1)+(-.35,-.35,.35,.35)
            bars = [p for p,_ in drawings if p.tl in box and p.br in box]
            if len(bars)!=2:
                continue
            top,bottom = sorted(bars,key=lambda p:p.y0)
            if (abs(top.y0-a.y0)<.65 and abs(bottom.y1-a.y1)<.65
                    and all(abs(p.x0-a.x1)<.7 and abs(p.x1-b.x0)<.7 for p in bars)
                    and not page.get_textbox(box).strip()):
                yield box


def mark_wrapped_links(rows):
    """Keep each physical piece of a URI on its own original baseline.

    Restrict continuations to the same region, with lexical evidence for
    a domain or URL component. Never capture an arbitrary following word.
    """
    for first,second in zip(rows,rows[1:]):
        line = ''.join(g.text for g in first).rstrip()
        scheme = re.search(r'https?://([^\s<>]*)$',line,re.I)
        if not scheme or not second:
            continue
        rest = ''.join(g.text for g in second)
        match = re.match(r'\s*([^\s<>]+)', rest)
        if not match:
            continue
        token = match[1].rstrip('.,;:!?)]')
        if not scheme[1]:
            if not re.match(r'(?:[\w-]+\.)+[a-z]{2,}(?:[/:?#]|$)',token,re.I):
                continue
        elif not (scheme[1].endswith(('/','-','_','?','=')) and
                  re.search(r'[a-zA-Z0-9][/_?.=-][a-zA-Z0-9]',token)):
            continue
        second[0].link_end = match.start(1)+len(token)


LINK = re.compile(r'(?:https?://|\bwww\.|\b(?:dx\.)?doi\.org/)[^\s<>]*|[\w.+%-]+@[\w.-]+',re.I)


def url_spans(row):
    text = ''.join(g.text for g in row)
    end = row[0].link_end if row else 0
    if end:
        yield len(text)-len(text.lstrip()), end, 'ref'
    for m in re.finditer(LINK.pattern + r'|[©®™]', text[end:], re.I):
        yield end+m.start(), end+m.start()+len(m.group().rstrip('.,;:!?')), 'ref'


def audit_line(row, audit):
    text = ''.join(g.text for g in row)
    if len(re.findall(r'\b[a-zA-Z]{3,}\b', text)) >= 4:
        box = bounds(g.rect for g in row if g.text.strip())
        audit['unassigned'].append([round(v, 1) for v in box])


NOTICE = re.compile(r'^(?:copyright\b|©\s*(?:\d{4}|the authors?\b)|all rights reserved\b'
                    r'|correspond(?:ence|ing author)\b|e-?mail\s*:)', re.I)


def row_records(rows):
    for i,(row,horizontal) in enumerate(rows):
        box = bounds(g.rect for g in row if g.text.strip())
        for g in row:
            g.row_id = i
        yield dict(id=i, area=[round(v,1) for v in box], role='unclassified')


def finish_rows(audit, regions):
    records = audit.get('lines', [])
    for number,r in enumerate(regions):
        for i in {g.row_id for row in r.rows for g in row if g.row_id>=0}:
            records[i].update(region=number, role='fallback' if r.error else
                              'partial' if r.retained else 'translated')
    audit['unassigned'] = [r['area'] for r in records if r['role']=='unassigned']
    audit['rowCounts'] = dict(Counter(r['role'] for r in records))


def edge_prose(rows, regions, height):
    """A page margin is a hint. Keep line wraps in confirmed body boxes."""
    boxes = [r.box for r in regions if r.kind == 'plain text'
             and (r.box.y1 > .94*height or r.box.y0 < .05*height)]
    if not boxes:
        return set()
    hits = {}
    for i, (row, horizontal) in enumerate(rows):
        if not horizontal:
            continue
        visible = [g for g in row if g.text.strip()]
        mid = (visible[0].x + visible[-1].rect.x1)/2
        if not any(b.x0 <= mid <= b.x1 and b.y0-5 <= visible[0].y <= b.y1+5
                   for b in boxes):
            continue
        text = ''.join(g.text for g in row)
        if (len(WORD.findall(text)) < 4 or
                re.search(r'©|https?://|www[.]|doi:|@|copyright|published by',text,re.I)):
            continue
        letters = [g for g in visible if g.text.isascii() and g.text.isalpha()]
        if len(letters) < 14:
            continue
        size = median(g.size for g in letters)
        face = Counter(g.font for g in letters).most_common(1)[0][0]
        y = median(g.y for g in letters)
        for j,box in enumerate(boxes):
            if (pdf.Point(mid,y-.32*size) in box and box.width > 15*size
                    and visible[0].x >= box.x0-size and visible[-1].rect.x1 <= box.x1+size):
                hits.setdefault((j,face),[]).append((i,y,size,visible[0].x))
    approved = set()
    for group in hits.values():
        for a,b in zip(group,group[1:]):
            if (abs(a[2]-b[2]) < .08*a[2] and .95*a[2] < b[1]-a[1] < 1.7*a[2]
                    and abs(a[3]-b[3]) < 2*a[2]):
                approved.update((a[0],b[0]))
    return approved


def missing_paragraphs(rows, records, regions, protected):
    """Recover a multi-line gap only when adjacent body text establishes
    its column, typeface, scale and line spacing. Nothing from a protected
    zone, bibliography, heading, isolated fragment or list can enter it.
    """
    owners = {g.row_id: r for r in regions if r.kind == 'plain text'
              for line in r.rows for g in line[:1]}
    def metrics(line):
        letters = [g for g in line if g.text.isascii() and g.text.isalpha()
                   and not MATH.search(g.font)]
        if len(letters) < 12:
            return None
        face = Counter(g.font for g in letters).most_common(1)[0][0]
        size = median(g.size for g in letters)
        if not size:
            return None
        return face, size, row_baseline(line,size)

    for i,(row,horizontal) in enumerate(rows):
        if not horizontal or records[i]['role']!='unassigned':
            continue
        text = ''.join(g.text for g in row).strip()
        if (not re.match('[A-Za-z]',text) or
                re.match(r'(?:fig(?:ure)?|table|algorithm|listing|scheme)\b',text,re.I)
                or len(WORD.findall(text))<6):
            continue
        current = metrics(row)
        if current is None:
            continue
        face,size,y = current
        prev = owners.get(i-1)
        if prev is None:
            continue
        # A fraction at the end of the preceding paragraph can be split
        # into many native runs. Use full-width prose lines as evidence.
        samples = []
        for line in prev.rows:
            info = metrics(line)
            if (info and info[0]==face and abs(info[1]-size)<.08*size and
                    line[-1].rect.x1-line[0].x>12*size):
                samples.append((line[0].x,line[-1].rect.x1,info[2]))
        if len(samples)<2:
            continue
        left=min(x for x,_,_ in samples)
        right=max(x for _,x,_ in samples)
        pitches=[b[2]-a[2] for a,b in zip(samples,samples[1:])
                 if size < b[2]-a[2] < 1.65*size]
        if not pitches or not .95*size<y-samples[-1][2]<2.35*size:
            continue
        if not (left-.3*size<=row[0].x<=left+2*size and
                abs(row[-1].rect.x1-right)<.65*size):
            continue
        group=[row]
        pitch=median(pitches)
        for j in range(i+1,len(rows)):
            line,h=rows[j]
            if not h or records[j]['role']!='unassigned':
                break
            info=metrics(line)
            if (not info or info[0]!=face or abs(info[1]-size)>.08*size or
                    abs(info[2]-y-pitch)>.18*size or abs(line[0].x-left)>.4*size
                    or line[-1].rect.x1>right+.5*size or line[0].text=='•'):
                break
            group.append(line)
            y=info[2]
        if len(group)<2:
            continue
        area=bounds(g.rect for line in group for g in line if g.text.strip())
        if not any(area.intersects(z) for z in protected):
            yield Region('plain text',area,group)


def analyze(page, boxes, bibliography=False, *, urls=False, audit=None, review=None):
    """Assign each native row at most once. Protected zones win collisions."""
    regions = [Region(kind, pdf.Rect(box)) for kind, _, box in boxes]
    protected = [r.box for r in regions if r.kind not in PROSE]
    rows = list(native_rows(page))
    records = list(row_records(rows))
    body_fonts = prose_fonts(rows)
    edge_rows = edge_prose(rows, regions, page.rect.height)
    # A theorem may set its entire prose in italics. Infer this from
    # recurring long words without relaxing single-letter math protection.
    italic=Counter()
    for line,horizontal in rows:
        if horizontal:
            for m in re.finditer(r'[A-Za-z]{5,}', ''.join(g.text for g in line)):
                face=line[m.start()].font
                if (re.search('Italic|Oblique',face,re.I) and not MATH.search(face)
                        and all(g.font==face for g in line[m.start():m.end()])):
                    italic[face]+=1
    body_fonts.update(font for font,count in italic.items() if count>=4)
    for line, _ in rows:
        for g in line:
            g.prose_face = g.font in body_fonts
    abstract = None
    excluded, bibliography = bibliography_rows(rows, regions, page.rect, bibliography)
    if not page.number:
        for row, _ in rows:
            text = ''.join(c.text for c in row).strip()
            if re.match(r'abstract\b', text, re.I):
                abstract = row[0].y
    if audit is not None:
        audit.update(lines=records, nativeRows=len(rows), bibliographyRows=len(excluded), unassigned=[])
    for i, (row, horizontal) in enumerate(rows):
        visible = [c for c in row if c.text.strip()]
        y = median(c.y for c in visible)
        size = median(c.size for c in visible)
        if len(visible) <= 4 and (re.search('CMEX|MTEX|esint',visible[0].font,re.I) or visible[0].text == '√'):
            y = anchor(visible, size)
        center = pdf.Point((visible[0].x + visible[-1].rect.x1)/2, y - .32*size)
        record = records[i]
        text = ''.join(g.text for g in row).strip()
        if i in excluded:
            record['role'] = 'bibliography'
            continue
        if i not in edge_rows and (center.y < page.rect.height*.05 or center.y > page.rect.height*.94):
            record['role'] = 'margin'
            continue
        zone = next((r.kind for r in regions if r.kind not in PROSE and center in r.box), None)
        if zone:
            record['role'] = zone
            continue
        # An equation may expose its entire TeX source as ActualText on
        # a single narrow glyph. It does not represent a prose line.
        if (text.startswith('\\') and len(re.findall(r'\\[a-zA-Z]+',text))>=2
                and re.search(r'[_^{}=]',text)
                and bounds(g.rect for g in visible).width < 2*size):
            record['role'] = 'formula_source'
            continue
        if NOTICE.match(text):
            record['role'] = 'metadata'
            continue
        candidates = [r for r in regions if r.kind in PROSE and center in r.box]
        if not candidates:
            record['role'] = 'fragment' if horizontal else 'rotated'
            if audit is not None and horizontal:
                count = len(audit['unassigned'])
                audit_line(row, audit)
                if len(audit['unassigned'])>count:
                    record['role'] = 'unassigned'
                    if review:
                        review(page, row, regions)
            continue
        r = min(candidates, key=lambda item: item.box.get_area())
        if abstract and y < abstract-1 and r.kind != 'title':
            record['role'] = 'frontMatter'
            continue
        record['role'] = 'object'
        if not horizontal or page.rotation:
            r.error = '非水平文字'
        # A summation's upper limit can protrude into the preceding box.
        if any(pdf.Point(center.x, y + .3*size) in rect for rect in protected) and not WORD.search(
                ''.join(c.text for c in row)):
            continue
        r.rows.append(row)
    if audit is not None and not page.rotation:
        recovered=list(missing_paragraphs(rows,records,regions,protected))
        regions.extend(recovered)
        if recovered:
            audit['recoveredParagraphs'] = len(recovered)
    # Recover list items missed between aligned neighbours. A bullet,
    # multiple aligned peers and ordinary horizontal prose must agree.
    # Protected blocks and the bibliography have already claimed their rows.
    bullets=[i for i,(row,h) in enumerate(rows) if h and
             records[i]['role'] in ('object','unassigned') and row[0].text=='•']
    for i in bullets:
        row=rows[i][0]
        size=row[0].size
        if (records[i]['role']!='unassigned' or
                not any(j!=i and abs(rows[j][0][0].x-row[0].x)<.35*size and
                        abs(rows[j][0][0].y-row[0].y)<10*size for j in bullets)):
            continue
        group=[row]
        for j in range(i+1,min(i+5,len(rows))):
            line,h=rows[j]
            if (not h or records[j]['role']!='unassigned' or j in bullets or
                    abs(line[0].x-row[0].x)>1.5*size or
                    not .9*size < line[0].y-group[-1][0].y < 1.6*size):
                break
            group.append(line)
        box=bounds(g.rect for line in group for g in line if g.text.strip())
        if not any(box.intersects(z) for z in protected):
            regions.append(Region('plain text',box,group))
    # Do not allocate the gap between two runs if it contains stationary ink.
    runs = []
    for r in regions:
        if not r.rows:
            continue
        group = []
        last = -1
        for row in r.rows:
            index = row[0].row_id
            if group and any(t['role']=='metadata' and
                             pdf.Rect(t['area']).intersects(r.box) for t in records[last+1:index]):
                runs.append(Region(r.kind,pdf.Rect(r.box),group,error=r.error))
                group = []
            group.append(row)
            last = index
        r.rows = group
        runs.append(r)
    regions = runs
    drawings = list(rules(page))
    # Proof end marks consist of two vertical and two horizontal strokes.
    # Keep them stationary and reserve their right margin.
    fixed = list(fixed_frames(page,drawings))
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
        mark_wrapped_citations(r.rows)
        if urls:
            mark_wrapped_links(r.rows)
        r.source = ' '.join(tokenize(row, r, list(url_spans(row)) if urls else ()) for row in r.rows)
        bind_rules(r, drawings, baselines, ink)
        if r.source.startswith('Abstract:'):
            r.source = r.source.removeprefix('Abstract:').strip()
            r.kind = 'abstract'
        r.source = re.sub(r'(?<=[a-z])- (?=[a-z])', '', r.source)
        if urls and any(LINK.search(''.join(g.text for g in row)) for row in r.rows):
            # Preserve author directories, ORCID lists and bare links.
            words = WORD.findall(MARK.sub('', r.source))
            if (len(words) < 4 or sum(w.islower() and len(w)>1 for w in words)<3):
                for line in r.rows:
                    for g in line:
                        records[g.row_id]['role'] = 'metadata'
                r.rows = []
        if re.search(r'@|https?://|©', r.source) or not re.search(r'[a-zA-Z]{2}', r.source):
            if audit is not None:
                for line in r.rows:
                    count = len(audit['unassigned'])
                    audit_line(line, audit)
                    if len(audit['unassigned'])>count:
                        for g in line:
                            records[g.row_id]['role'] = 'unassigned'
            r.rows = []
        if r.source.count('[') != r.source.count(']') or '\ufffd' in r.source:
            r.error = '引用跨区或编码异常'
    output = []
    for r in regions:
        if r.rows:
            output.extend(separate_stacks(r, drawings, urls))
    return output, bibliography


def separate_stacks(region, drawings, urls):
    """Keep conflicting physical lines fixed. Translate the disjoint runs.

    No row can change order or be duplicated. Reject the split if the
    untouched ink overlaps the available box on either side.
    """
    rows, size = region.rows, region.size
    if region.error != '多层或交错文字' or len(rows) < 5 or region.kind != 'plain text':
        return [region]
    bases = [row_baseline(row, size) for row in rows]
    conflicts = [i for i in range(len(rows)-1) if bases[i+1]-bases[i] < .72*size]
    if not conflicts:
        return [region]
    left, right = min(conflicts), max(conflicts)+2
    # Include raised/lowered neighbours belonging to the same ink band.
    while left > 0 and min(bases[left:right])-bases[left-1] < 1.15*size:
        left -= 1
    while right < len(rows) and bases[right]-max(bases[left:right]) < 1.15*size:
        right += 1
    # Reserve protruding script ink once. Recursively using full font
    # boxes here would grow across an entire tightly set column.
    if left or right < len(rows):
        ink = bounds(g.rect for row in rows[left:right] for g in row if g.text.strip())
        while left and bases[left-1]+.27*size > ink.y0:
            left -= 1
        while right < len(rows) and bases[right]-.92*size < ink.y1:
            right += 1
    if left < 2:
        left = 0
    if len(rows)-right < 2:
        right = len(rows)
    if not left and right == len(rows):
        return [region]
    fixed = ink
    parts = []
    for start,end in ((0,left),(left,right),(right,len(rows))):
        if start == end:
            continue
        band = rows[start:end]
        ys = bases[start:end]
        box = pdf.Rect(region.box.x0, min(ys)-.92*size, region.box.x1, max(ys)+.27*size)
        locked = start == left and end == right
        if not locked and (box & fixed).height > .06*size:
            return [region]
        r = Region(region.kind, box, band, size=size, original_box=pdf.Rect(box))
        text = ' '.join(tokenize(line, r, list(url_spans(line)) if urls else ()) for line in band)
        r.source = re.sub(r'(?<=[a-z])- (?=[a-z])', '', text)
        if locked:
            r.error = '交错行局部保留'
        else:
            if (not re.search('[A-Za-z]{3}',r.source) or r.source.count('[')!=r.source.count(']')
                    or re.search(r'@|https?://|©|\ufffd',r.source)):
                return [region]
            ink = bounds(g.rect for row in band for g in row if g.text.strip())
            bind_rules(r, drawings, ys, ink)
        parts.append(r)
    return parts
