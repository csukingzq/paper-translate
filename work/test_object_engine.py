"""Offline regression for native layout, placeholder integrity and rollback."""
import unittest
from unittest.mock import Mock
from types import SimpleNamespace

import pymupdf as pdf

from object_engine import compose, report
from object_layout import Glyph, Region, analyze, bibliography_state, tokenize
from object_translate import translate_one, valid
from object_typeset import changed_zones, plan
from object_vectors import Outlines


def sample(text, styles=None):
    styles = styles or {}
    row = []
    for i, ch in enumerate(text):
        size, y, font = styles.get(i, (10, 40, 'Roman'))
        row.append(Glyph(ch, 5*i, y, size, font, pdf.Rect(5*i, y-size, 5*i+5, y+2)))
    r = Region('plain text', pdf.Rect(0, 25, 300, 44), size=10)
    r.source = tokenize(row, r)
    return r


class Objects(unittest.TestCase):
    def test_citation(self):
        r = sample('see [e.g., 9,10] here.')
        self.assertEqual(r.source, 'see {M1} here.')
        self.assertEqual(r.objects[0].kind, 'ref')

    def test_figure_ranges(self):
        r = sample('Figure 2 and Figs. 3–5 in Section 3.2, year 2024.')
        self.assertEqual(r.source, 'Figure {M1} and Figs. {M2} in Section {M3}, year 2024.')

    def test_script_punctuation(self):
        r = sample('field pl,ref and more', {i:(7,42,'Roman') for i in range(7,12)})
        self.assertEqual(r.source, 'field {M1} and more')
        self.assertEqual(''.join(c.text for c in r.objects[0].glyphs), 'pl,ref')

    def test_detached_mark_and_mixed_style(self):
        r = sample('see ˜mkr here', {4:(10,38,'Roman'),5:(10,40,'Italic'),
                                      6:(10,40,'Italic'),7:(10,40,'Bold')})
        self.assertEqual(r.source, 'see {M1} here')

    def test_missing_repeated_and_reordered_objects(self):
        r = sample('see [1] and [2]')
        for text in ('见{M2}', '见{M1}{M1}', '见{M2}{M1}', '见{M1}{M2}{X}', 'see {M1}{M2}'):
            self.assertFalse(valid(r, text))
        translator = Mock()
        translator.llm_translate.side_effect = ['见{M1}', '见{M1}和{M2}']
        translate_one(r, translator)
        self.assertEqual(r.translated, '见{M1}和{M2}')
        translator.llm_translate.return_value = '遗漏'
        translator.llm_translate.side_effect = None
        r = sample('see [1]')
        translate_one(r, translator)
        self.assertTrue(r.error)
        self.assertFalse(r.translated)

    def test_appendix_after_references(self):
        self.assertTrue(bibliography_state(False, ['References', '1. Some author']))
        self.assertFalse(bibliography_state(True, ['A. Appendix']))
        self.assertFalse(bibliography_state(True, ['A.1.2. Theory']))

    def test_overflow_is_atomic(self):
        r = sample('text')
        r.translated = '过长的译文'*60
        plan(r, pdf.Font('china-s'))
        self.assertTrue(r.error)
        self.assertFalse(r.placements)

    def test_vector_roundtrip_and_header(self):
        with pdf.open() as src, pdf.open() as atlas:
            p = src.new_page(width=320, height=240)
            p.insert_text((15, 28), 'Research Article')
            p.insert_text((15, 95), 'see [1] for details')
            boxes = [('abandon',1,(10,15,210,35)), ('title',1,(12,16,209,32)),
                     ('plain text',1,(12,78,280,99))]
            rs, _ = analyze(p,boxes)
            self.assertEqual(len(rs),1)
            r = rs[0]
            self.assertEqual(r.source, 'see {M1} for details')
            Outlines(p).extract(r.objects[0], atlas)
            r.translated = '详见{M1}'
            fonts = {False:SimpleNamespace(name='china-s',buffer=None,font=pdf.Font('china-s'))}
            zones = {0:[pdf.Rect(10,15,210,35)]}
            with compose(src,{0:rs},atlas,fonts,zones,lambda *a:None) as out:
                self.assertEqual(report({0:rs})['referenceObjects'],1)
                self.assertFalse(changed_zones(src[0],out[0],zones[0]))
                self.assertIn('详见',out[0].get_text())
                self.assertNotIn('details',out[0].get_text())
                self.assertIn('details',src[0].get_text())

    def test_modified_protected_ink(self):
        with pdf.open() as doc:
            doc.new_page(width=200,height=220)
            doc.new_page(width=200,height=220)
            zone = pdf.Rect(20,55,135,92)
            doc[0].insert_text((30,70),'Equation (5)')
            self.assertEqual(changed_zones(doc[0],doc[1],[zone]),[zone])


class StreamLayout(unittest.TestCase):
    def test_independent_rule_and_paints(self):
        from object_stream import remove
        with pdf.open() as d, pdf.open() as atlas:
            p = d.new_page(width=300, height=200)
            p.insert_text((30, 82), 'where x is defined')
            x = p.search_for('x')[0]
            p.draw_line((x.x0,74),(x.x1,74),width=.4)
            p.draw_line((174,74),(185,74),width=.4)
            p.insert_text((30,101), 'Equation (1)')
            r, = analyze(p,[('plain text',1,(29,67,150,85))])[0]
            self.assertFalse(r.error)
            obj, = r.objects
            self.assertEqual(len(obj.rules),1)
            Outlines(p).extract(obj,atlas)
            self.assertEqual(len(atlas[0].get_drawings()),2)
            self.assertFalse(remove(p,[r]))
            self.assertEqual(len(p.get_drawings()),1)
            self.assertIn('Equation (1)',p.get_text())
            self.assertNotIn('where',p.get_text())

    def test_mask_is_owned_by_only_one_object(self):
        from object_stream import remove
        with pdf.open() as d:
            p = d.new_page(width=300, height=200)
            p.insert_text((30, 82), 'where x is defined')
            x = p.search_for('x')[0]
            ref = p.get_contents()[0]
            mask = b'\nq 5 0 0 .5 %g 126 cm BI /IM true /W 1 /H 1 /BPC 1 ID \x00\nEI Q' % x.x0
            d.update_stream(ref,d.xref_stream(ref)+mask)
            rs, _ = analyze(p,[('plain text',1,(29,67,150,85))])
            self.assertTrue(rs[0].objects[0].rules[0].mask)
            self.assertFalse(remove(p,rs))
            self.assertFalse(p.get_image_info())

    def test_origin_filter_keeps_interleaved_text(self):
        from object_layout import native_rows
        from object_stream import remove
        with pdf.open() as d:
            p = d.new_page()
            p.insert_text((33,55),'ABC')
            row = next(native_rows(p))[0]
            remove(p,[Region('plain text',p.rect,rows=[[row[0],row[2]]])])
            self.assertEqual(p.get_text().strip(),'B')

    def test_form_and_transparent_bitmap(self):
        from object_layout import Vector, native_rows
        from object_vectors import isolate, bitmap
        with pdf.open() as d, pdf.open() as atlas:
            p = d.new_page()
            p.insert_text((33,55),'ABC')
            row = next(native_rows(p))[0]
            obj = Vector('math',[row[1]],55)
            isolate(p,obj,atlas)
            self.assertEqual(atlas[0].get_text().strip(),'B')
            pix = pdf.Pixmap(bitmap(obj,atlas))
            self.assertTrue(pix.alpha)
            self.assertGreater(pix.height,40)

    def test_stacked_fraction(self):
        from object_layout import join_stacks
        rows = [[Glyph(c,x,y,s,'Roman',pdf.Rect(x,y-s,x+5,y+2))]
                for c,x,y,s in [('x',10,40,10),('1',16,36,7),('2',16,44,7),('y',10,52,10)]]
        joined = join_stacks(rows,10)
        self.assertEqual(len(joined),2)
        self.assertEqual(''.join(c.text for c in joined[0]).strip(),'x12')

    def test_citation_math_and_diacritics(self):
        self.assertEqual(sample('a na¨ıve approach').source,'a naïve approach')
        r = sample('a (test) x (test)')
        self.assertEqual(r.source,'a (test) {M1} (test)')
        self.assertEqual(sample('see [e.g., 9,10]').objects[0].kind,'ref')
        self.assertEqual(sample('on (−∞,1] and more').source,'on {M1} and more')

    def test_segmentation_keeps_global_numbering(self):
        r = sample('See [1]. Compare [2].')
        t = Mock()
        t.llm_translate.side_effect = ['失序','失序','见{M1}。','比较{M1}。']
        translate_one(r,t)
        self.assertEqual(r.translated,'见{M1}。 比较{M2}。')
        self.assertEqual(r.segments,2)

    def test_retained_sentence_is_reported(self):
        r = sample('See [1]. Compare [2].')
        t = Mock()
        t.llm_translate.side_effect = ['失序','失序','见{M1}。','失序','失序']
        translate_one(r,t)
        self.assertIn('Compare {M2}.',r.translated)
        info = report({0:[r]})
        self.assertEqual(info['partialRegions'],1)
        self.assertLess(info['translatedCharacters'],info['sourceCharacters'])

    def test_column_sharing_and_barrier(self):
        from object_typeset import share_space
        fonts = {False:SimpleNamespace(font=pdf.Font('china-s'))}
        for barrier in ([],[pdf.Rect(0,14,55,15)]):
            rows = [Region('plain text',pdf.Rect(0,0,55,14),size=10,translated='正文示例需要两行'),
                    Region('plain text',pdf.Rect(0,15,55,45),size=10,translated='短句')]
            for r in rows:
                plan(r,fonts[False].font)
            self.assertTrue(rows[0].error)
            share_space(rows,fonts,barrier)
            self.assertEqual(bool(rows[0].error),bool(barrier))
            self.assertFalse(rows[0].box.intersects(rows[1].box))

    def test_artifact_prompt_is_not_a_translation(self):
        r = sample('Now')
        translator = Mock()
        translator.llm_translate.side_effect = ['未提供待翻译的科学文本片段。', '现在']
        translate_one(r,translator)
        self.assertEqual(r.translated,'现在')

    def test_bibliography_and_appendix_on_one_page(self):
        with pdf.open() as doc:
            page = doc.new_page()
            for y, text in [(60,'Old reference'),(90,'A'),(105,'Supplementary results'),
                            (130,'Here we prove a theorem.')]:
                page.insert_text((55,y),text)
            rs, bib = analyze(page,[('plain text',1,(50,45,300,155))],True)
            self.assertFalse(bib)
            self.assertNotIn('Old reference',rs[0].source)
            self.assertIn('prove',rs[0].source)

    def test_cmyk_group_survives_copy(self):
        from object_engine import copy_group
        with pdf.open() as src, pdf.open() as dst:
            p = src.new_page()
            src.xref_set_key(p.xref,'Group','<</S/Transparency/CS/DeviceCMYK>>')
            dst.insert_pdf(src)
            copy_group(p,dst[0])
            self.assertEqual(dst.xref_get_key(dst[0].xref,'Group/CS')[1],'/DeviceCMYK')


class JournalLayout(unittest.TestCase):
    def test_right_column_continues_bibliography_above_heading(self):
        with pdf.open() as doc:
            p = doc.new_page(width=500, height=550)
            p.insert_text((265,55), '[25] Author. Some paper.')
            p.insert_text((265,71), 'A continuation with no label.')
            p.insert_text((30,55), 'Funding and acknowledgments.')
            p.insert_text((30,100), 'References')
            p.insert_text((30,125), '[1] First paper.')
            blocks = [('plain text',1,rect) for rect in [(25,40,236,200), (260,40,480,200)]]
            rs, bib = analyze(p,blocks)
            self.assertTrue(bib)
            self.assertEqual([r.source for r in rs], ['Funding and acknowledgments.'])

    def test_right_column_heading_keeps_left_conclusion(self):
        with pdf.open() as doc:
            p = doc.new_page(width=500,height=550)
            p.insert_text((265,55),'References')
            p.insert_text((265,80),'[1] Author. Paper.')
            p.insert_text((30,130),'Final conclusion.')
            blocks = [('plain text',1,rect) for rect in [(25,40,236,200), (260,40,480,200)]]
            rs,bib = analyze(p,blocks)
            self.assertTrue(bib)
            self.assertEqual([r.source for r in rs],['Final conclusion.'])

    def test_parallel_reference_lists_leave_right_prose(self):
        with pdf.open() as doc:
            p = doc.new_page(width=500,height=550)
            for x, y, line in [(30,65,'Conclusions.'),(30,125,'[1] A. Author, Optics (2001).'),
                               (265,65,'Further discussion.'),(265,125,'[2] B. Author, Light (2010).')]:
                p.insert_text((x,y),line)
            blocks = [('plain text',1,rect) for rect in [(25,40,236,200), (260,40,480,200)]]
            rs,bib = analyze(p,blocks)
            self.assertTrue(bib)
            self.assertEqual([r.source for r in rs],['Conclusions.', 'Further discussion.'])

    def test_front_references_and_numbered_body(self):
        self.assertTrue(bibliography_state(False,['References and links','First entry']))
        self.assertFalse(bibliography_state(True,['Last entry','1. Introduction','Body text']))
        self.assertFalse(bibliography_state(False,['[1] Compute the integral','[2] Check the result']))
        self.assertTrue(bibliography_state(True,['[5] A. Smith, Supplementary material (2015)']))

    def test_raised_vector_arrow_needs_nucleus(self):
        from object_layout import join_stacks
        def fragments(x):
            return [[Glyph(c,x0,y,s,f,pdf.Rect(x0,y-s,x0+5,y+1))]
                    for c,x0,y,s,f in [('E',40,75,10,'Math'),('*',x,65,7,'Arrow')]]
        self.assertEqual(len(join_stacks(fragments(40),10)),1)
        self.assertEqual(len(join_stacks(fragments(48),10)),2)

    def test_reversed_equation_fragments(self):
        from object_layout import ordered_fragments
        rows = [[Glyph(ch,x,30,10,'Symbol',pdf.Rect(x,21,x+4,31))]
                for x,ch in [(35,')'),(25,'('),(30,'y'),(20,'\uf03d'),(15,'x')]]
        joined, = ordered_fragments(rows,10)
        self.assertEqual(''.join(g.text for g in joined),'x\uf03d(y)')
        self.assertEqual(len(list(ordered_fragments(rows[:3],10))),3)

    def test_missing_math_mapping_and_wrapped_bracket(self):
        self.assertEqual(sample('let 푁 vary',{4:(10,40,'NewTXMI')}).source,'let {M1} vary')
        self.assertEqual(sample('the ⟨...⟩ here').source,'the {M1} here')
        self.assertEqual(sample('Garc´ıa').source,'García')
        self.assertIn(' [Fig.',sample('spin x [Fig. 3b,').source)

    def test_render_latin_fallback(self):
        from object_typeset import render
        with pdf.open() as d:
            p = d.new_page()
            r = sample('author')
            r.translated = 'Mužić'
            face = SimpleNamespace(name='Symbol',buffer=None,font=pdf.Font('symb'))
            plan(r,face.font)
            self.assertFalse(r.error)
            render(p,[r],None,{False:face})
            self.assertIn(r.translated,p.get_text())

    def test_denominator_clearance_stops_at_next_block(self):
        from object_typeset import clear_overhangs
        with pdf.open() as d:
            p = d.new_page()
            p.draw_rect((40,60,55,81),color=None,fill=(0,0,0))
            r = Region('plain text',pdf.Rect(30,80,140,92),size=10)
            r.placements = [('正文',(30,89),1)]
            other = Region('plain text',pdf.Rect(30,93,140,110),size=10)
            zones = [pdf.Rect(30,50,120,81)]
            clear_overhangs(p,[r],[r,other],zones)
            self.assertFalse(r.reflow)
            clear_overhangs(p,[r],[r],zones)
            self.assertGreater(r.box.y0,82)
            self.assertAlmostEqual(r.box.y0+9,r.placements[0][1][1])

    def test_legacy_web_annotation_requires_uri_action(self):
        from object_links import web_address
        doc = Mock()
        link = dict(kind=pdf.LINK_LAUNCH, xref=4)
        doc.xref_get_key.side_effect = [('name','/URI'),('string','dx.doi.org/10.1000/example')]
        self.assertEqual(web_address(doc,link),'https://dx.doi.org/10.1000/example')
        doc.xref_get_key.side_effect = [('name','/Launch')]
        self.assertIsNone(web_address(doc,link))
        doc.xref_get_key.side_effect = [('name','/URI'),('string','file:///tmp/input')]
        self.assertIsNone(web_address(doc,link))

    def test_remap_only_unique_number(self):
        from object_links import remap
        with pdf.open() as d:
            d.new_page()
            d.new_page()
            src, dst = d[0], d[1]
            src.insert_text((25,70),'7,')
            dst.insert_text((40,50),'Fig. 7')
            box = src.search_for('7,')[0]
            r = Region('plain text',pdf.Rect(20,30,230,90))
            self.assertEqual(remap(box,[r],src,dst),dst.search_for('7')[0])
            dst.insert_text((40,75),'Fig. 7')
            self.assertIsNone(remap(box,[r],src,dst))

    def test_nested_form_at_offset(self):
        with pdf.open() as src, pdf.open() as small, pdf.open() as atlas:
            small.new_page(width=85,height=24).insert_text((2,16),'Long text')
            p = src.new_page(width=400,height=500)
            p.show_pdf_page(pdf.Rect(210,110,295,134),small,0)
            p.show_pdf_page(pdf.Rect(210,230,295,254),small,0)
            rs,_ = analyze(p,[('plain text',1,(200,106,306,144))])
            self.assertEqual(len(rs),1)
            rs[0].translated = '译文'
            fonts = {False:SimpleNamespace(name='china-s',buffer=None,font=pdf.Font('china-s'))}
            with compose(src,{0:rs},atlas,fonts,{0:[]},lambda *a:None) as out:
                self.assertIn('译文',out[0].get_text())
                self.assertEqual(out[0].get_text().count('Long text'),1)
                self.assertGreater(out[0].search_for('Long text')[0].y0,200)
