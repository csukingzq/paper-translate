"""Map reference hotspots through the same transforms as their glyphs."""
import pymupdf as pdf

from object_layout import Vector


def remap(box, regions):
    for r in regions:
        if r.error or not r.box.intersects(box):
            continue
        for obj, dest, _ in r.placements:
            if isinstance(obj, Vector) and obj.ink.intersects(box):
                return (box & obj.ink) * obj.ink.torect(dest)
        # A hotspot in reflowed prose has no reliable destination on the page.
        return None
    return box


def insert(page, params):
    try:
        page.insert_link(params)
    except (ValueError, RuntimeError):
        # Malformed optional annotations must not invalidate the PDF.
        return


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
            elif kind == pdf.LINK_URI and link.get('uri','').startswith(('https://','http://','mailto:')):
                params = dict(kind=kind, uri=link['uri'])
            else:
                continue
            if dual:
                insert(page, {**params, 'from':link['from']})
                if 'to' in params:
                    params['to'] = params['to'] + (output[positions[target]].rect.width/2, 0)
            mapped = remap(link['from'], plans[n])
            if mapped and not mapped.is_empty:
                offset = page.rect.width/2 if dual else 0
                insert(page, {**params, 'from':mapped+(offset,0,offset,0)})
