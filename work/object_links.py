"""Map reference hotspots through the same transforms as their glyphs."""
import re

import pymupdf as pdf

from object_layout import Vector


def remap(box, regions, source=None, output=None, offset=0):
    for r in regions:
        if r.error or getattr(r,'pinned',False) or not (r.original_box or r.box).intersects(box):
            continue
        for obj, dest, _ in r.placements:
            if isinstance(obj, Vector) and obj.ink.intersects(box):
                return (box & obj.ink) * obj.ink.torect(dest)
        # The second number in "Figs. 6 and 7" can be translated as
        # ordinary text. Recover it only if the paragraph has one match.
        if source is not None and output is not None:
            label = source.get_textbox(box).strip().rstrip('.,;:')
            if re.fullmatch(r'[0-9]{1,4}', label):
                delta = (offset, 0, offset, 0)
                clip = r.box + delta
                hits = output.search_for(label, clip=clip)
                if len(hits) == 1 and re.search(r'(?<!\d)'+label+r'(?!\d)', output.get_textbox(clip)):
                    return hits[0] - delta
        return None
    return box


def insert(page, params):
    try:
        page.insert_link(params)
    except (ValueError, RuntimeError):
        # Malformed optional annotations must not invalidate the PDF.
        return


def web_address(doc, link):
    uri = link.get('uri', '')
    if link['kind'] == pdf.LINK_URI and uri.startswith(('https://','http://','mailto:')):
        return uri
    # MuPDF reports scheme-less URI annotations as launch actions.
    # Never promote a genuine file launch or an unresolved named target.
    if link['kind'] == pdf.LINK_LAUNCH and link.get('xref'):
        xref = link['xref']
        if doc.xref_get_key(xref, 'A/S') == ('name', '/URI'):
            kind, value = doc.xref_get_key(xref, 'A/URI')
            if kind == 'string' and re.fullmatch(
                    r'(?:www\.(?:[a-z0-9-]+\.)+[a-z]{2,}|(?:dx\.)?doi\.org)/[^\s\\]+', value, re.I):
                return 'https://' + value
    return None


def restore_links(source, output, plans, dual=False):
    positions = {n:i for i,n in enumerate(plans)}
    for n, i in positions.items():
        page = output[i]
        for link in source[n].get_links():
            target = link.get('page')
            kind = link['kind']
            if kind in (pdf.LINK_GOTO, pdf.LINK_NAMED) and target in positions:
                point = link.get('to')
                if not isinstance(point, pdf.Point):
                    point = pdf.Point(0, 0)
                elif kind == pdf.LINK_NAMED:
                    # MuPDF returns named destinations in PDF coordinates.
                    point = point * source[target].transformation_matrix
                params = dict(kind=pdf.LINK_GOTO, page=positions[target], to=point)
            elif uri := web_address(source, link):
                params = dict(kind=pdf.LINK_URI, uri=uri)
            else:
                continue
            if dual:
                insert(page, {**params, 'from':link['from']})
                if 'to' in params:
                    params['to'] = params['to'] + (output[positions[target]].rect.width/2, 0)
            offset = page.rect.width/2 if dual else 0
            mapped = remap(link['from'], plans[n], source[n], page, offset)
            if mapped and not mapped.is_empty:
                insert(page, {**params, 'from':mapped+(offset,0,offset,0)})
