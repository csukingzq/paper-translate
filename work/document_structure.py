"""Document-wide, range-independent section decisions. No page handles retained."""
from dataclasses import dataclass
import re
from statistics import median

from object_layout import REFS, ENTRY, PUBLICATION, leaves_bibliography, reference_start


@dataclass(frozen=True)
class Line:
    text: str
    x: float
    right: float
    y: float
    size: float


@dataclass(frozen=True)
class Section:
    previous: bool
    headings: tuple
    decisions: tuple
    gutter: float

    def matches(self, glyph):
        return any(abs(glyph.x-x)<2 and abs(glyph.y-y)<2 for x,y in self.headings)

    def __bool__(self):
        return self.previous

    def describe(self):
        return dict(previous=self.previous, decisions=self.decisions, gutter=round(self.gutter, 1))


def page_lines(page):
    lines = []
    for block in page.get_text('dict', flags=0)['blocks']:
        for line in block.get('lines', ()):
            spans = line['spans']
            text = ''.join(s['text'] for s in spans).strip()
            if not text or line['dir'][0]<.99:
                continue
            x,y = spans[0]['origin']
            lines.append(Line(text, x, line['bbox'][2], y, spans[0]['size']))
    # Require sustained text to either side of a blank gutter. A table
    # with short cells must not change reading order on the rest of the page.
    w = page.cropbox.width
    body = [l for l in lines if l.right-l.x > .24*w]
    left = [l for l in body if l.right <= .51*w]
    right = [l for l in body if l.x >= .49*w]
    gutter = 0
    if min(len(left),len(right)) >= 5 and len(left)+len(right)>.72*len(body):
        gutter = (median(l.right for l in left)+median(l.x for l in right))/2
        lines.sort(key=lambda l: (l.x>=gutter, l.y))
    return lines, gutter, page.cropbox.height


def hanging_entries(heading, lines, gutter):
    """Cross-check aligned author names and indented continuation lines.

    Use only the local column. Horizontal fragments on another column's
    baseline cannot explain a repeated hanging indent in this one.
    """
    unit = max(heading.size, 1)
    local = sorted((l for l in lines if l.y>heading.y+.5*unit
                    and -.5*unit < l.x-heading.x < 4*unit
                    and (not gutter or (l.x>=gutter)==(heading.x>=gutter))),
                   key=lambda l:l.y)[:22]
    if not local or local[0].y-heading.y > 5*unit:
        return False
    entries = 0
    continuations = 0
    pieces = []
    last = heading.y
    for l in local:
        if l.y-last>5*unit:
            break
        last = l.y
        pieces.append(l.text)
        if abs(l.x-heading.x) < .42*unit:
            if (ENTRY.match(l.text) or re.match(r"^[A-ZÀ-Þ][^,]{1,36},\s*[A-Z]\.", l.text)):
                entries += 1
        elif l.right-l.x > 7*unit and l.x>heading.x+.5*unit:
            continuations += 1
    return entries>=2 and continuations>=2 and bool(PUBLICATION.search(' '.join(pieces)))


def classify(line, lines, following, gutter, height):
    peers = [p for p in lines if p is not line and abs(p.y-line.y)<.45*line.size
             and (p.right<=line.x or p.x>=line.right)]
    if not .05*height < line.y < .94*height:
        return 'margin'
    same = [p for p in peers if not gutter or (p.x>=gutter)==(line.x>=gutter)]
    if len(peers)==1 and peers[0].x>line.right and re.fullmatch(r'[.·\s]*\d{1,4}',peers[0].text):
        if not any(ENTRY.match(t) for t in following[:3]):
            return 'contents'
    # Several short labels on one baseline are stronger evidence than
    # citations below them. The opposite column may contain real entries.
    labels = [p for p in peers if 1<len(p.text)<26 and not ENTRY.match(p.text)]
    if hanging_entries(line, lines, gutter):
        return 'bibliography'
    if (len(labels)>=2 and not any(ENTRY.match(p.text) for p in peers)
            or any(p in same and not p.text.isdigit() for p in labels)):
        return 'column'
    tail = ' '.join(following)
    if (PUBLICATION.search(tail) and
            (re.search(r'\b[A-Z]\.|,\s*[A-Z]|et al\.|doi[:.]|arXiv:',tail)
             or any(ENTRY.match(t) for t in following[:8]))):
        return 'bibliography'
    if not peers and (any(ENTRY.match(t) for t in following[:4]) or
                      len(PUBLICATION.findall(tail))>=2):
        return 'bibliography'
    if not peers and line.text.isupper() and re.search(r',\s*[A-Z]\.',tail):
        return 'bibliography'
    return 'uncertain'


def preflight(doc):
    """Use the next page as evidence even if no part of it will be translated."""
    result = []
    previous = False
    stream = (page_lines(page) for page in doc)
    current = next(stream, None)
    while current is not None:
        lines, gutter, height = current
        current = next(stream, None)
        texts = [l.text for l in lines]
        tail = texts + ([l.text for l in current[0][:48]] if current else [])
        events = []
        heads = []
        initial = previous
        start = reference_start(texts) if not previous else None
        for i,line in enumerate(lines):
            if REFS.fullmatch(line.text):
                reason = classify(line, lines, tail[i+1:i+49], gutter, height)
                events.append(dict(x=round(line.x,1), y=round(line.y,1), role=reason))
                if reason == 'bibliography':
                    heads.append((line.x,line.y))
                    previous = True
            elif i==start:
                previous = True
            elif previous and leaves_bibliography(line.text,tail[i+1] if i+1<len(tail) else ''):
                previous = False
        result.append(Section(initial,tuple(heads),tuple(events),gutter))
    return result
