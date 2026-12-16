"""English to Chinese path. Only commit validated region edits."""
from pathlib import Path
from math import ceil
from types import SimpleNamespace

import pymupdf as pdf

import pages
from object_layout import MARK, Vector, analyze, finish_rows, native_rows, row_records
from document_structure import preflight
from object_links import restore_links
from object_translate import translate, prose_chars, join_page_breaks, translate_columns, translate_breaks
from object_typeset import (Typeface, check_erasure, check_vectors, erase, origins, plan,
                            render, changed_zones, share_space, clear_overhangs)
from object_vectors import Outlines, isolate, bitmap
from structured_layout import StructuredLayoutModel
from inplace import listing_boxes, inline_captions, repair, borrow_space, english_left


def scan_overlay(page):
    """An invisible OCR layer cannot remove English embedded in a scan."""
    if not any((pdf.Rect(x['bbox']) & page.rect).get_area() >= .82*page.rect.get_area()
               for x in page.get_image_info()):
        return False
    return any(s['type'] == 3 and any(not chr(c[0]).isspace() for c in s['chars'])
               for s in page.get_texttrace())


def bind_overlaps(region, extract_object):
    """Validate the relationships between isolated outlines before translation.

    TeX can put a large operator, its upper bound and its lower bound in
    different native rows. A shape check of each individual outline cannot
    detect a detached limit. Fuse intersecting neighbours when the only
    separator is whitespace. Do not guess across prose or distant lines.
    """
    objects = region.objects
    if len(objects)<2:
        return
    markers = list(MARK.finditer(region.source))
    if [int(m[1]) for m in markers] != list(range(1,len(objects)+1)):
        raise ValueError('对象顺序不明确')
    join = set()
    active = []
    for j in sorted(range(len(objects)),key=lambda n:objects[n].ink.x0):
        b = objects[j].ink
        active = [i for i in active if objects[i].ink.x1>b.x0]
        for i in active:
            overlap = b & objects[i].ink
            if min(overlap.width,overlap.height)<max(.65,.09*region.size):
                continue
            first,last = sorted((i,j))
            if (last-first!=1 or region.source[markers[first].end():markers[last].start()].strip()
                    or abs(objects[i].baseline-objects[j].baseline)>1.25*region.size):
                region.error='相邻公式字形交叠'
                return
            join.add(last)
        active.append(j)
    if not join:
        return
    merged,parts = [],[]
    end=0
    for i,(item,marker) in enumerate(zip(objects,markers)):
        if i in join:
            prev=merged[-1]
            atom=Vector('math',prev.glyphs+item.glyphs,item.baseline,
                        rules=prev.rules+item.rules)
            extract_object(atom)
            merged[-1]=atom
        else:
            merged.append(item)
            parts.extend((region.source[end:marker.start()],'{M%d}'%len(merged)))
        end=marker.end()
    region.objects=merged
    region.source=''.join(parts)+region.source[end:]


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
        boxes = list(inline_captions(page,boxes))
        boxes.extend(listing_boxes(page))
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
                    if kind in ('isolate_formula', 'formula_caption', 'abandon', 'figure', 'table', 'listing')]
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
                def extract_object(obj):
                    try:
                        outlines.extract(obj, atlas)
                    except (ValueError, RuntimeError, pdf.FileDataError):
                        isolate(page, obj, atlas)
                for obj in region.objects:
                    extract_object(obj)
                bind_overlaps(region,extract_object)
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
                original = r.box
                # Borrow independently on each side. A descender may
                # already extend into a neighbour's line allowance.
                for top,bottom in ((area.y0,area.y1), (area.y0,original.y1),
                                   (original.y0,area.y1)):
                    trial = pdf.Rect(original.x0, top, original.x1, bottom)
                    if (trial.height <= original.height or any(trial.intersects(z) for z in zones)
                            or any(trial.intersects(o.box) for o in regions if o is not r)):
                        continue
                    r.box, r.error = trial, ''
                    plan(r, face)
                    if not r.error:
                        break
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
                clear_overhangs(page,group,regions,zones,fonts)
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
        borrow_space(original,regions,zones[n],fonts)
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
                clear_overhangs(page, ready, regions, zones[n], fonts)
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
                    r.error = '公式轮廓或墨量校验失败'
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
                            'pinned':r.pinned,
                            'verified':sum(isinstance(item,Vector) for item,_,_ in r.placements) if not r.error else 0,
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
        raise ValueError('公式保护模式目前支持英文译简体中文，请切换到 PDF2zh。')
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
        join_page_breaks(plans,source)
        translate([r for rs in plans.values() for r in rs], config.translator, host['pool_max_workers'],
                  lambda i,n: update('翻译正文和图注',i,n,20,55))
        translate_breaks(plans,source,config.translator)
        translate_columns(plans,config.translator)
        fonts = {bold:Typeface(bold, ''.join(r.translated for rs in plans.values() for r in rs
                                              if (r.kind == 'title') == bold)) for bold in (True, False)}
        with compose(source, plans, atlas, fonts, zones, update, audits) as mono:
            repair(mono,plans,zones,atlas,config.translator,host['pool_max_workers'],update,audits)
            for i,(n,rs) in enumerate(plans.items()):
                if mono[i].rect != source[n].rect:
                    raise ValueError('页面尺寸校验失败')
                finish_rows(audits[i],rs)
                audits[i]['placements'] = [
                    dict(region=j, kind=item.kind, mode=item.mode, source=list(item.ink),
                         target=list(rect), scale=scale)
                    for j,r in enumerate(rs) if not r.error and not r.pinned
                    for item,rect,scale in r.placements if isinstance(item,Vector)]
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
            listingPages=[a['page'] for a in audits if a['rowCounts'].get('listing')],
            pinnedRegions=sum(r.pinned for rs in plans.values() for r in rs),
            verifiedObjects=sum(r['verified'] for r in result['diagnostics']['regions']),
            uncoveredRegions=sum(bool(r.error or r.retained or english_left(r.translated))
                                 for rs in plans.values() for r in rs),
            unassignedLines=sum(len(a['unassigned']) for a in audits),
            scanPages=[a['page'] for a in audits if a['scan']])
        diagnostics = result['diagnostics']
        for (n,rs),a in zip(plans.items(),audits):
            a['uncoveredLines'] = a['unassigned']
        diagnostics['reviewPages'] = [n+1 for (n,rs),a in zip(plans.items(),audits)
            if a['unassigned'] or a['scan'] or any(r.error or r.retained or english_left(r.translated) for r in rs)]
        diagnostics['uncoveredLines'] = sum(len(a['uncoveredLines']) for a in audits)
        if vision:
            result['diagnostics']['vision'] = vision.report()
    return result
