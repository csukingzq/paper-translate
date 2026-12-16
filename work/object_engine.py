"""Experimental English to Chinese path. Only commit validated region edits."""
from pathlib import Path
from math import ceil
from types import SimpleNamespace

import pymupdf as pdf

import pages
from object_layout import analyze, finish_rows, native_rows, row_records
from document_structure import preflight
from object_links import restore_links
from object_translate import translate, prose_chars
from object_typeset import (Typeface, check_erasure, check_vectors, erase, origins, plan,
                            render, changed_zones, share_space, clear_overhangs)
from object_vectors import Outlines, isolate, bitmap
from structured_layout import StructuredLayoutModel


def scan_overlay(page):
    """An invisible OCR layer cannot remove English embedded in a scan."""
    if not any((pdf.Rect(x['bbox']) & page.rect).get_area() >= .82*page.rect.get_area()
               for x in page.get_image_info()):
        return False
    return any(s['type'] == 3 and any(not chr(c[0]).isspace() for c in s['chars'])
               for s in page.get_texttrace())


def extract(source, indices, model, atlas, update, vision=None, audits=None):
    plans = {}
    items = [SimpleNamespace(page_number=i) for i in indices]
    config = SimpleNamespace(raise_if_cancelled=lambda: None)
    zones = {}
    structure = preflight(source)
    for p, result in model.handle_document(items, source, config, lambda *args: None):
        n = p.page_number
        page = source[n]
        boxes = [(result.names[b.cls], float(b.conf), list(map(float,b.xyxy)))
                 for b in sorted(result.boxes, key=lambda b:b.xyxy[1])]
        bibliography = structure[n]
        audit = dict(page=n+1, scan=scan_overlay(page), unassigned=[],
                     structure=bibliography.describe())
        if audits is not None:
            audits.append(audit)
        if audit['scan']:
            audit['lines'] = list(row_records(native_rows(page)))
            audit['nativeRows'] = len(audit['lines'])
            for row in audit['lines']:
                row['role'] = 'scan'
            regions = []
        else:
            if vision:
                vision.inspect(page, boxes, bibliography)
            regions, bibliography = analyze(page, boxes, bibliography, urls=True, audit=audit,
                                            review=getattr(vision, "review", None))
        zones[n] = [pdf.Rect(rect) for kind,_,rect in boxes
                    if kind in ('isolate_formula', 'formula_caption', 'abandon', 'figure', 'table')]
        plans[n] = regions
        update('分析页面和公式', len(plans), len(indices), 0, 16)
    if vision:
        vision.repair(source, plans, zones, update)
    for n, regions in plans.items():
        page = source[n]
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


def verified_subset(candidates, valid, budget=32):
    """Try independent runs, then combinations. Bound extra page renders.

    Accepted entries always passed together. Neither a successful half nor
    two successful singletons imply their union is safe.
    """
    kept = []
    attempts = 0
    def attempt(group):
        nonlocal attempts
        if not group or attempts>=budget:
            return
        attempts += 1
        if valid(kept + group):
            kept.extend(group)
        elif len(group)>1:
            mid = len(group)//2
            attempt(group[:mid])
            attempt(group[mid:])
    mid = len(candidates)//2
    attempt(candidates[:mid])
    attempt(candidates[mid:])
    return kept, attempts


def isolate_conflicts(original, before, ready, regions, atlas, fonts, zones, descend_forms, audit):
    def valid(group):
        saved = [(r.box,r.placements,r.reflow) for r in group]
        try:
            with pdf.open() as scratch:
                scratch.insert_pdf(original.parent, from_page=original.number,
                                   to_page=original.number, links=False)
                page = scratch[0]
                copy_group(original, page)
                if erase(page, group, descend_forms=descend_forms) or check_erasure(before,page,group):
                    if not retry_stream(original,scratch,0,group,before):
                        return False
                    page = scratch[0]
                clear_overhangs(page,group,regions,zones)
                render(page,group,atlas,fonts)
                return not (any(check_vectors(page,group,atlas)) or changed_zones(original,page,zones))
        except (RuntimeError,ValueError,pdf.FileDataError):
            return False
        finally:
            for r,state in zip(group,saved):
                r.box,r.placements,r.reflow = state

    kept, attempts = verified_subset(ready,valid)
    ids = {id(r) for r in kept}
    rejected = [r for r in ready if id(r) not in ids]
    # Never loop on divergent trial and output page serialization.
    if not rejected:
        rejected = ready[-1:]
    if audit is not None:
        audit.setdefault('transactions',[]).append(dict(candidates=len(ready),
            attempts=attempts, rejected=[i for i,r in enumerate(regions)
                                         if any(r is x for x in rejected)]))
    return rejected


def copy_group(original, output):
    """insert_pdf and show_pdf_page can omit the page transparency group."""
    if original.parent.xref_get_key(original.xref, 'Group')[0] == 'null':
        return
    m = pdf.mupdf
    src, dst = pdf._as_pdf_page(original), pdf._as_pdf_page(output)
    group = m.pdf_dict_gets(src.obj(), 'Group')
    if group.pdf_is_dict():
        m.pdf_dict_puts(dst.obj(), 'Group', m.pdf_graft_object(dst.doc(), group))


def retry_stream(original, dst, i, regions, before):
    from object_stream import erase_complete_runs
    # Parse only on a disposable page. A corrupt or unsupported stream
    # must not defeat the ordinary region rollback.
    with pdf.open() as scratch:
        scratch.insert_pdf(original.parent, from_page=original.number,
                           to_page=original.number, links=False)
        try:
            if not erase_complete_runs(scratch[0], regions):
                return False
            if check_erasure(before, scratch[0], regions):
                return False
        except Exception:
            return False
        dst.delete_page(i)
        dst.insert_pdf(scratch, links=False)
        copy_group(original, dst[i])
        return True


def compose(source, plans, atlas, fonts, zones, update, audits=None):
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
        audit = audits[i] if audits is not None else None
        def conflicts():
            return isolate_conflicts(original,before,ready,regions,atlas,fonts,zones[n],
                                     descend_forms,audit)
        descend_forms = False
        precise = False
        out.insert_pdf(source, links=False, from_page=n, to_page=n, final=int(i==len(plans)-1))
        while True:
            copy_group(original, out[i])
            ready = [r for r in regions if not r.error]
            if not ready:
                break
            direct = precise and retry_stream(original, out, i, ready, before)
            page = out[i]
            missed = [] if direct else erase(page, ready, descend_forms=descend_forms)
            bad = missed or check_erasure(before, page, ready)
            if bad and not precise:
                precise = True
                if retry_stream(original, out, i, ready, before):
                    direct, bad, page = True, False, out[i]
            if bad and not descend_forms and original.get_xobjects():
                # A Form's local BBox omits the placement transform. Retry
                # with independent instances and the same safety checks.
                descend_forms = True
                out.delete_page(i)
                out.insert_pdf(source, links=False, from_page=n, to_page=n)
                continue
            if bad:
                failed = missed or conflicts()
                for r in failed:
                    r.error = '未定位到原矢量线' if missed else '替换文字影响其他字形'
            else:
                clear_overhangs(page, ready, regions, zones[n])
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
                        if direct and audits is not None:
                            audits[i]['streamRepair'] = True
                        break
                    if not precise:
                        # Sanitization itself may have shifted unrelated ink.
                        # Tentatively retry the whole set without it once.
                        precise = True
                    else:
                        failed = conflicts()
                        for r in failed:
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
        if audit is not None:
            finish_rows(audit, regions)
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
                            'localGuards':r.local_guards if not r.error else 0,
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
        vision = None
        if host.get('vision_home'):
            from object_vision import VisualRepair
            vision = VisualRepair(host['vision_home'], host['vision_cache'])
        audits = []
        plans, zones = extract(source, indices, StructuredLayoutModel(config.doc_layout_model), atlas, update, vision, audits)
        audits.sort(key=lambda a: a['page'])
        plans = {n:plans[n] for n in indices}
        translate([r for rs in plans.values() for r in rs], config.translator, host['pool_max_workers'],
                  lambda i,n: update('翻译正文和图注',i,n,20,55))
        fonts = {bold:Typeface(bold, ''.join(r.translated for rs in plans.values() for r in rs
                                              if (r.kind == 'title') == bold)) for bold in (True, False)}
        with compose(source, plans, atlas, fonts, zones, update, audits) as mono:
            from reading import add_reading
            passages = add_reading(source,mono,plans,atlas,audits,config.translator,
                                   host['pool_max_workers'],update,copy_group)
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
                        right = mono[i].rect
                        page = dual.new_page(width=offset*2,height=right.height)
                        copy_group(source[n], page)
                        page.show_pdf_page(box, source, n)
                        page.show_pdf_page(right+(offset,0,offset,0), mono, i)
                    restore_links(source, dual, plans, dual=True)
                    dual.save(result['dual'], garbage=3, deflate=True)
        result['diagnostics'] = report(plans)
        result['diagnostics'].update(pageAudit=audits,
            readingPassages=sum(not p.failure for p in passages),
            readingFailures=sum(bool(p.failure) for p in passages),
            readingPages=sorted({p.page+1 for p in passages if not p.failure}),
            uncoveredRegions=sum((r.error!='' or r.retained>0) and
                not any(p.page==n and p.region==j and not p.failure for p in passages)
                for n,rs in plans.items() for j,r in enumerate(rs)),
            unassignedLines=sum(len(a['unassigned']) for a in audits),
            scanPages=[a['page'] for a in audits if a['scan']])
        diagnostics = result['diagnostics']
        diagnostics['unchangedPages'] = [n for n in diagnostics['unchangedPages']
                                         if n not in diagnostics['readingPages']]
        for a in audits:
            supplied = {i for r in a.get('reading',[]) if not r['reason'] for i in r['rows']}
            a['uncoveredLines'] = [r['area'] for r in a['lines']
                                   if r['role']=='unassigned' and r['id'] not in supplied]
        diagnostics['uncoveredLines'] = sum(len(a['uncoveredLines']) for a in audits)
        if vision:
            result['diagnostics']['vision'] = vision.report()
    return result
