"""Experimental English to Chinese path. Only commit validated region edits."""
from pathlib import Path
from math import ceil
from types import SimpleNamespace

import pymupdf as pdf

import pages
from object_layout import analyze, bibliography_state
from object_links import restore_links
from object_translate import translate, prose_chars
from object_typeset import Typeface, check_erasure, check_vectors, erase, origins, plan, render, changed_zones, share_space
from object_vectors import Outlines, isolate, bitmap
from structured_layout import StructuredLayoutModel


def extract(source, indices, model, atlas, update):
    plans = {}
    items = [SimpleNamespace(page_number=i) for i in indices]
    config = SimpleNamespace(raise_if_cancelled=lambda: None)
    zones = {}
    last = -1
    bibliography = False
    for p, result in model.handle_document(items, source, config, lambda *args: None):
        n = p.page_number
        page = source[n]
        boxes = [(result.names[b.cls], float(b.conf), list(map(float,b.xyxy)))
                 for b in sorted(result.boxes, key=lambda b:b.xyxy[1])]
        # Page-range jobs can start in the middle of the bibliography.
        for skipped in range(last+1, n):
            bibliography = bibliography_state(bibliography, source[skipped].get_text().splitlines())
        last = n
        regions, bibliography = analyze(page, boxes, bibliography)
        zones[n] = [pdf.Rect(rect) for kind,_,rect in boxes
                    if kind in ('isolate_formula', 'formula_caption', 'abandon', 'figure', 'table')]
        outlines = None
        for region in regions:
            if not region.objects or region.error:
                continue
            try:
                if outlines is None:
                    outlines = Outlines(page)
                for obj in region.objects:
                    try:
                        outlines.extract(obj, atlas)
                    except (ValueError, RuntimeError, pdf.FileDataError):
                        isolate(page, obj, atlas)
            except (ValueError, RuntimeError, pdf.FileDataError):
                region.error = '无法完整提取矢量字形'
        plans[n] = regions
        update('分析页面和公式', len(plans), len(indices), 0, 20)
    return plans, zones


def plan_page(regions, fonts, zones=()):
    for j, r in enumerate(regions):
        for other in regions[:j]:
            overlap = r.box & other.box
            if overlap.width < min(r.size, other.size) or overlap.is_empty:
                continue
            above, below = sorted((r, other), key=lambda item: item.box.y0)
            if (overlap.height <= .5*min(r.size, other.size) and
                    above.box.y1 < below.box.y1 and not above.error and not below.error):
                # Ascender and descender allowances can overlap even for
                # separate paragraphs. Split this slack before fitting.
                midpoint = (above.box.y1 + below.box.y0)/2
                above.box.y1 = midpoint
                below.box.y0 = midpoint
            elif overlap.height > .2*min(r.size, other.size):
                r.error = other.error = '文字区域重叠'
    for r in regions:
        if not r.error:
            face = fonts[r.kind == 'title'].font
            plan(r, face)
            if r.error == '原区域空间不足' and r.objects:
                # A tall fraction may already extend outside the text line.
                # Reuse that vertical extent only when its neighbours permit.
                area = pdf.Rect(r.box)
                for obj in r.objects:
                    area.y0 = min(area.y0, obj.ink.y0)
                    area.y1 = max(area.y1, obj.ink.y1)
                if (area.height > r.box.height and not any(area.intersects(z) for z in zones)
                        and not any(area.intersects(other.box) for other in regions if other is not r)):
                    original = r.box
                    r.box, r.error = area, ''
                    plan(r, face)
                    if r.error:
                        r.box = original


def unsafe_regions(original, before, candidates):
    # Bisect the candidate set on fresh page copies to isolate failed edits.
    if len(candidates) == 1:
        yield candidates[0]
        return
    middle = len(candidates)//2
    for group in (candidates[:middle], candidates[middle:]):
        with pdf.open() as scratch:
            scratch.insert_pdf(original.parent, from_page=original.number, to_page=original.number)
            page = scratch[0]
            if erase(page, group) or check_erasure(before, page, group):
                yield from unsafe_regions(original, before, group)


def copy_group(original, output):
    """insert_pdf and show_pdf_page can omit the page transparency group."""
    if original.parent.xref_get_key(original.xref, 'Group')[0] == 'null':
        return
    m = pdf.mupdf
    src, dst = pdf._as_pdf_page(original), pdf._as_pdf_page(output)
    group = m.pdf_dict_gets(src.obj(), 'Group')
    if group.pdf_is_dict():
        m.pdf_dict_puts(dst.obj(), 'Group', m.pdf_graft_object(dst.doc(), group))


def compose(source, plans, atlas, fonts, zones, update):
    """Run tentative edits on a page copy. Retry without offending regions.

    Each pass either commits a page or reduces the candidate set. Subset only
    the newly embedded Chinese fonts, never the publisher's math fonts.
    """
    out = pdf.open()
    for i, (n, regions) in enumerate(plans.items()):
        original = source[n]
        plan_page(regions, fonts, zones[n])
        anchored = [(pdf.Rect(r.box), list(r.placements), r.error) for r in regions]
        share_space(regions, fonts, zones[n])
        before = origins(original)
        out.insert_pdf(source, links=False, from_page=n, to_page=n, final=int(i==len(plans)-1))
        while True:
            copy_group(original, out[i])
            ready = [r for r in regions if not r.error]
            if not ready:
                break
            page = out[i]
            missed = erase(page, ready)
            bad = missed or check_erasure(before, page, ready)
            if bad:
                failed = missed or list(unsafe_regions(original, before, ready))
                for r in failed or ready:
                    r.error = '未定位到原矢量线' if missed else '替换文字影响其他字形'
            else:
                render(page, ready, atlas, fonts)
                failed_vectors = list(check_vectors(page, ready, atlas))
                for r, obj in failed_vectors:
                    if obj.mode != 'bitmap':
                        try:
                            obj.png = bitmap(obj, atlas)
                            obj.mode = 'bitmap'
                            continue
                        except (RuntimeError, ValueError):
                            pass
                    r.error = '公式对象墨量异常'
                if not failed_vectors:
                    changed = changed_zones(original, page, zones[n])
                    if not changed:
                        break
                    failed = [r for r in ready if any(r.box.intersects(z) for z in changed)]
                    for r in failed or ready:
                        r.error = '受保护区域发生变化'
            # Borrowed space is no longer available if a neighbour reverts.
            # Restore original anchors, then try the remaining independent edits.
            for r, (box, positions, reason) in zip(regions, anchored):
                if r.reflow:
                    r.box, r.placements = box, positions
                    r.error = r.error or reason
                    r.reflow = False
            out.delete_page(i)
            out.insert_pdf(source, links=False, from_page=n, to_page=n)
        update('校验公式与排版', i+1, len(plans), 75, 22)
    return out


def report(plans):
    details = []
    for n,regions in plans.items():
        for r in regions:
            details.append({'page':n+1, 'kind':r.kind, 'area':[round(x,1) for x in r.box],
                            'sourceArea':[round(x,1) for x in (r.original_box or r.box)],
                            'characters':prose_chars(r.source),
                            'retainedCharacters':prose_chars(r.source) if r.error else r.retained,
                            'stacked':r.stacked, 'reflow':r.reflow, 'segments':r.segments,
                            'scale':r.placements[0][2] if r.placements and not r.error else None,
                            'rules':sum(len(o.rules) for o in r.objects),
                            'masks':sum(rule.mask for o in r.objects for rule in o.rules),
                            'forms':sum(o.mode=='form' for o in r.objects),
                            'bitmaps':sum(o.mode=='bitmap' for o in r.objects),
                            'math':sum(o.kind=='math' for o in r.objects),
                            'references':sum(o.kind=='ref' for o in r.objects),
                            'reason':r.error})
    ok = [d for d in details if not d['reason']]
    return {'formulaProtected': True, 'translatedRegions':len(ok), 'fallbackRegions':len(details)-len(ok),
            'partialRegions':sum(bool(d['retainedCharacters']) for d in ok),
            'sourceCharacters':sum(d['characters'] for d in details),
            'translatedCharacters':sum(d['characters']-d['retainedCharacters'] for d in ok),
            'ruleCount':sum(d['rules'] for d in ok),
            'bitmapCount':sum(d['bitmaps'] for d in ok),
            'inlineObjects':sum(d['math'] for d in ok), 'referenceObjects':sum(d['references'] for d in ok),
            'unchangedPages':[n+1 for n,rs in plans.items() if not any(not r.error for r in rs)],
            'regions':details}


def run(config, host, mode, emit):
    def update(stage, i, total, start, span):
        emit(dict(type='progress', stage=f'{stage} {i}/{total}', completed=i, total=total,
                  percent=round(start+span*i/total, 1)))

    if not host['lang_out'].lower().startswith('zh'):
        raise ValueError('公式保护测试版目前支持英文译简体中文，请切换到 PDF2zh。')
    folder = Path(host['engine_dir'])
    result = {'mono':None,'dual':None}
    with pdf.open(host['input']) as source, pdf.open() as atlas:
        indices = pages.page_indices(host['pages'], len(source))
        plans, zones = extract(source, indices, StructuredLayoutModel(config.doc_layout_model), atlas, update)
        plans = {n:plans[n] for n in indices}
        translate([r for rs in plans.values() for r in rs], config.translator, host['pool_max_workers'],
                  lambda i,n: update('翻译正文和图注',i,n,20,55))
        fonts = {bold:Typeface(bold, ''.join(r.translated for rs in plans.values() for r in rs
                                              if (r.kind == 'title') == bold)) for bold in (True, False)}
        with compose(source, plans, atlas, fonts, zones, update) as mono:
            if mode != 'dual':
                result['mono'] = str(folder/'translated.pdf')
                restore_links(source, mono, plans)
                mono.save(result['mono'], garbage=3, deflate=True)
            if mode != 'mono':
                result['dual'] = str(folder/'bilingual.pdf')
                with pdf.open() as dual:
                    for i,n in enumerate(indices):
                        box = source[n].rect
                        offset = ceil(box.width)
                        page = dual.new_page(width=offset*2,height=box.height)
                        copy_group(source[n], page)
                        page.show_pdf_page(box, source, n)
                        page.show_pdf_page(box+(offset,0,offset,0), mono, i)
                    restore_links(source, dual, plans, dual=True)
                    dual.save(result['dual'], garbage=3, deflate=True)
        result['diagnostics'] = report(plans)
    return result
