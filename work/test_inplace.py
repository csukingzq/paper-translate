import unittest
from unittest.mock import Mock

import pymupdf as pdf

from inplace import inline_captions, repair, slots
import numpy as np
from object_layout import (Glyph, Region, Vector, analyze, anchor, mark_wrapped_citations,
                           native_rows, tokenize)
from object_stream import erase_complete_runs
from object_translate import join_page_breaks, translate_columns
from object_typeset import check_erasure, origins, same_ink


class PageReading(unittest.TestCase):
    def test_stationary_inline_limit_below_its_box(self):
        from object_typeset import clear_overhangs
        with pdf.open() as doc:
            page = doc.new_page()
            page.draw_rect((60,65,64,82),color=None,fill=(0,0,0))
            limit = Glyph('0',60,82,6,'Times',pdf.Rect(60,77,64,83))
            prev = Region('plain text',pdf.Rect(40,62,90,74),[[limit]],size=10,error='fixed')
            r = Region('plain text',pdf.Rect(40,80,240,95),size=10)
            r.placements = [('正文',(40,89),1)]
            clear_overhangs(page,[r],[prev,r],[])
            self.assertGreater(r.box.y0,83)
            self.assertEqual(r.placements[0][1][1],r.box.y0+9)
            self.assertEqual(prev.box.y1,74)

    def test_cluster_continuation_must_be_traced(self):
        from object_vectors import Outlines
        page = Mock()
        page.rect = pdf.Rect(0,0,200,200)
        page.get_svg_image.return_value = (
            '<path id="font_1_1" d="M0 0L1 0L1 1Z"/>'
            '<use data-text="f" href="#font_1_1" transform="matrix(4,0,0,4,50,50)"/>')
        pair = [(102,4,(50,50),()),(102,-1,(50,50),())]
        page.get_texttrace.return_value = [dict(font='Times',chars=pair)]
        first = Glyph('f',50,50,8,'Times',pdf.Rect(50,44,54,51))
        tail = Glyph('f',54,50,8,'Times',pdf.Rect(54,44,54,51))
        obj = Vector('math',[first,tail],50)
        with pdf.open() as atlas:
            Outlines(page).extract(obj,atlas)
            self.assertEqual(len(atlas),1)
            self.assertEqual(len(atlas[0].get_drawings()),1)
            pair.pop()
            with self.assertRaises(ValueError):
                Outlines(page).extract(obj,atlas)

    def test_cross_column_word_preserves_order_and_placeholders(self):
        from object_translate import translate_breaks
        with pdf.open() as doc:
            doc.new_page()
            a = Region('plain text',pdf.Rect(50,655,280,740),size=10,
                       source='Reaction {M1} is col-',translated='反应 {M1} 是集体',objects=[object()])
            b = Region('plain text',pdf.Rect(300,50,530,145),size=10,
                       source='lective in {M1}.',translated='在 {M1} 中。',objects=[object()])
            translator = Mock()
            translator.llm_translate.return_value = '反应 {M2} 在 | {M1} 中是集体的。'
            translate_breaks({0:[b,a]},doc,translator)
            self.assertEqual(b.translated,'在 {M1} 中。')
            translator.llm_translate.return_value = '反应 {M1} 在 | {M2} 中是集体的。'
            translate_breaks({0:[b,a]},doc,translator)
            self.assertEqual(b.translated,'{M1} 中是集体的。')
            translator.reset_mock()
            a.source='Entire sentence.'
            translate_breaks({0:[b,a]},doc,translator)
            translator.llm_translate.assert_not_called()

    def gap_page(self, count=2, font='helv', protect=False, first=None):
        text = 'The result follows immediately from our earlier argument.'
        with pdf.open() as doc:
            page = doc.new_page()
            for j in range(2+count):
                page.insert_text((50,100+12*j), first if j==2 and first else text,
                                 fontsize=10, fontname='helv' if j<2 else font)
            boxes = [('plain text',1,(45,87,340,115))]
            if protect:
                boxes.append(('isolate_formula',1,(45,117,340,144)))
            audit = {}
            regions,_ = analyze(page, boxes, audit=audit)
            return regions, audit.get('recoveredParagraphs',0)

    def test_page_edge_keeps_prose_but_not_footer(self):
        with pdf.open() as doc:
            page = doc.new_page(width=360,height=500)
            for y in [468,480]:
                page.insert_text((45,y),'Here we give our results for the new analysis.',fontsize=10)
            page.insert_text((165,496),'45',fontsize=10)
            audit = {}
            regions,_ = analyze(page,[('plain text',1,(42,456,301,499))],audit=audit)
            self.assertEqual(len(regions[0].rows),2)
            self.assertEqual(audit['lines'][-1]['role'],'margin')
            self.assertFalse(analyze(page,[('abandon',1,(42,456,301,499))])[0])

    def test_join_attested_word_across_page_break(self):
        with pdf.open() as doc:
            doc.new_page()
            doc.new_page()
            a = Region('plain text',pdf.Rect(45,713,554,743))
            b = Region('plain text',pdf.Rect(45,60,554,150))
            a.source = 'We measured the {M1} micro-'
            b.source = 'scope. The next sample is {M1}.'
            join_page_breaks({0:[a],1:[b]},doc)
            self.assertTrue(a.source.endswith('-'))
            b.source = 'scope. The microscope is {M1}.'
            join_page_breaks({0:[a],1:[b]},doc)
            self.assertEqual(a.source,'We measured the {M1} microscope.')
            self.assertEqual(b.source,'The microscope is {M1}.')

    def test_short_continuation_before_display_follows_column_edge(self):
        with pdf.open() as doc:
            doc.new_page()
            doc.new_page()
            tail = Region('plain text',pdf.Rect(310,700,535,733),size=10,
                          source='The following coefficients depend on the coeffi-')
            head = Region('plain text',pdf.Rect(60,110,121,122),size=10,
                          rows=[[]],source='cients given by:')
            body = Region('plain text',pdf.Rect(60,200,285,350),size=10,
                          source='Here we derive the result.')
            other = Region('plain text',pdf.Rect(310,109,535,130),size=10,
                           source='cients from {M1}.')
            join_page_breaks({0:[tail],1:[other,body,head]},doc)
            self.assertTrue(tail.source.endswith('coefficients'))
            self.assertEqual(head.source,'given by:')
            self.assertEqual(other.source,'cients from {M1}.')

    def test_short_line_without_matching_column_or_adjacent_page(self):
        from object_translate import split_sentences
        with pdf.open() as doc:
            for _ in range(3):
                doc.new_page()
            tail = Region('plain text',pdf.Rect(310,700,535,733),size=10,source='These coeffi-')
            head = Region('plain text',pdf.Rect(60,110,121,122),size=10,
                          rows=[[]],source='cients include:')
            body = Region('plain text',pdf.Rect(60,210,285,340),size=10,source='More text.')
            self.assertFalse(list(split_sentences({0:[tail],1:[head]},doc)))
            self.assertFalse(list(split_sentences({0:[tail],2:[head,body]},doc)))
            self.assertEqual(len(list(split_sentences({0:[tail],1:[head,body]},doc))),1)
            join_page_breaks({0:[tail],1:[head,body]},doc)
            self.assertEqual(head.source,'cients include:')

    def test_parallel_math_lists_need_matching_arity(self):
        from object_translate import parallel_lists
        def token(s):
            return Vector('math',[Glyph(c,0,0,10,'CM',pdf.Rect()) for c in s],0)
        s = 'Here {M1} are functions of {M2}, {M3}, and {M4} are constants.'
        r = Region('plain text',pdf.Rect(),source=s,objects=list(map(token,['a,b,c','x','y,z','u,v'])))
        self.assertEqual(parallel_lists(r),s.replace('{M3},','{M3};'))
        self.assertEqual(r.source,s)
        for term in ('y','f(y,z)','x+y,z'):
            r.objects[2] = token(term)
            self.assertEqual(parallel_lists(r),s)

    def test_trailing_modifier_after_false_full_stop(self):
        from object_translate import translate_breaks
        with pdf.open() as doc:
            doc.new_page()
            doc.new_page()
            a = Region('plain text',pdf.Rect(300,620,530,735),size=10,
                       source='We measured scattering',translated='我们测量了散射。')
            b = Region('plain text',pdf.Rect(60,84,290,155),size=10,
                       source='by a sphere. The result follows.',translated='由球体。结果如下。')
            tr = Mock()
            tr.llm_translate.return_value = '我们测量了 | 球体的散射。结果如下。'
            translate_breaks({0:[a],1:[b]},doc,tr)
            self.assertEqual(a.translated+b.translated,'我们测量了球体的散射。结果如下。')
            tr.reset_mock()
            a.translated = '我们测量了散射。'
            b.source = 'where'
            translate_breaks({0:[a],1:[b]},doc,tr)
            tr.llm_translate.assert_not_called()

    def test_ambiguous_intro_requires_adjacent_display(self):
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((45,95),'By substitution we then obtain')
            boxes = [(k,1,(40,80,230,100)) for k in ['plain text','abandon']]
            self.assertEqual(list(inline_captions(page,boxes)),boxes)
            boxes.append(('isolate_formula',1,(60,106,450,140)))
            self.assertEqual(list(inline_captions(page,boxes)),boxes[::2])

    def test_column_retranslation_keeps_math_on_its_side(self):
        a = Region('plain text',pdf.Rect(45,730,290,760),[[],[]],size=10,
                   source='We measured the sample at',translated='我们在下列条件下测量')
        b = Region('plain text',pdf.Rect(310,710,555,722),[[]],size=10,
                   source='{M1} K.',objects=[object()],translated='{M1} K 时。')
        translator = Mock()
        translator.llm_translate.return_value = '我们测量了{M1} | 条件下的样本。'
        translate_columns({0:[a,b]},translator)
        self.assertEqual(a.translated,'我们在下列条件下测量')
        translator.llm_translate.return_value = '我们测量了样本， | 温度为{M1} K。'
        translate_columns({0:[a,b]},translator)
        self.assertEqual((a.translated,b.translated),('我们测量了样本，','温度为{M1} K。'))

    def test_same_column_body_gap(self):
        regions,count = self.gap_page()
        self.assertEqual(count,1)
        self.assertEqual([[line[0].row_id for line in r.rows] for r in regions],
                         [[0,1],[2,3]])

    def test_no_gap_recovery_from_single_line_or_other_face(self):
        self.assertEqual(self.gap_page(count=1)[1],0)
        self.assertEqual(self.gap_page(font='heit')[1],0)

    def test_gap_recovery_respects_protected_regions_and_labels(self):
        self.assertEqual(self.gap_page(protect=True)[1],0)
        self.assertEqual(self.gap_page(first='Fig. result follows immediately from our earlier argument.')[1],0)

    def test_page_numbers_in_separate_form_survive(self):
        with pdf.open() as src, pdf.open() as footer:
            foot = footer.new_page(width=100, height=25)
            foot.insert_text((5,15),'Page 3')
            p = src.new_page()
            p.insert_text((45,75),'Read this complete sentence.')
            p.show_pdf_page(pdf.Rect(200,730,300,755),footer,0)
            p.clean_contents()
            regions,_ = analyze(p,[('plain text',1,(30,60,460,81))])
            before = origins(p)
            self.assertTrue(erase_complete_runs(p,regions))
            self.assertFalse(check_erasure(before,p,regions))
            self.assertEqual(p.get_text().strip(),'Page 3')

    def test_untouched_form_cannot_own_an_edit(self):
        with pdf.open() as src, pdf.open() as inset:
            inset.new_page(width=150,height=60).insert_text((8,30),'Inside the form')
            p=src.new_page()
            p.show_pdf_page(pdf.Rect(20,80,170,140),inset,0)
            p.clean_contents()
            regions,_=analyze(p,[('plain text',1,(20,80,170,140))])
            self.assertFalse(erase_complete_runs(p,regions))
            self.assertIn('Inside',p.get_text())

    def test_bare_links_are_not_prose(self):
        with pdf.open() as src:
            page = src.new_page()
            page.insert_text((32,100),'www.example.org/papers')
            audit = {}
            regions,_ = analyze(page,[('plain text',1,(20,75,490,115))],urls=True,audit=audit)
            self.assertFalse(regions)
            self.assertEqual(audit['lines'][0]['role'],'metadata')

    def test_same_mass_moved_or_missing_exponent(self):
        before = np.full((60, 450), 255, np.uint8)
        before[15:42, :420] = 0
        before[4:8, 422:426] = 0
        after = before.copy()
        self.assertTrue(same_ink(before, after))
        after[4:8, 422:426] = 255
        self.assertFalse(same_ink(before, after))
        after[49:53, 422:426] = 0
        self.assertEqual(before.sum(), after.sum())
        self.assertFalse(same_ink(before, after))

    def glyphs(self, text):
        return [Glyph(ch, i*6, 90, 10, 'Times', pdf.Rect(i*6,80,i*6+6,92))
                for i,ch in enumerate(text)]

    def test_scripts_stay_in_one_vector(self):
        row = self.glyphs('where x₂⁻¹ is fixed')
        region = Region('plain text', pdf.Rect(0,78,180,93), [row], size=10)
        region.source = tokenize(row,region)
        self.assertEqual(region.source,'where {M1} is fixed')
        self.assertEqual(''.join(g.text for g in region.objects[0].glyphs),'x₂⁻¹')
        self.assertEqual([p.source for p in slots(region)],['where','is fixed'])

    def test_wrapped_reference_does_not_consume_words(self):
        rows = [self.glyphs(s) for s in ('see [12,','13] for details')]
        mark_wrapped_citations(rows)
        region = Region('plain text', pdf.Rect(0,70,180,93), rows, size=10)
        self.assertEqual([tokenize(row,region) for row in rows],
                         ['see {M1}', '{M2} for details'])
        self.assertEqual([o.kind for o in region.objects],['ref','ref'])

    def test_upper_left_integral_origin(self):
        sign = Glyph('´',35,92,10,'esint10',pdf.Rect(35,92,41,104))
        self.assertAlmostEqual(anchor([sign],10),100)

    def test_equation_number_is_protected_next_to_display(self):
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((55,90),'This follows directly from relation (A9)')
            box = page.search_for('(A9)')[0]
            boxes = [('plain text',1,(45,71,453,103)), ('formula_caption',1,box)]
            self.assertEqual(list(inline_captions(page,boxes)),boxes[:1])
            boxes.append(('isolate_formula',1,(280,70,335,105)))
            self.assertEqual(list(inline_captions(page,boxes)),boxes)

    def test_pinned_formula_and_page_geometry(self):
        with pdf.open() as doc, pdf.open() as atlas:
            page = doc.new_page(width=320,height=220)
            page.insert_text((40,100),'where')
            page.insert_text((90,100),'x')
            page.insert_text((96,94),'2',fontsize=7)
            clip = pdf.Rect(86,80,107,110)
            original = page.get_pixmap(clip=clip, matrix=pdf.Matrix(5,5)).samples
            row = next(native_rows(page))[0]
            r = Region('plain text',pdf.Rect(39,87,108,104),[row],size=11,
                       source='where',error='原区域空间不足')
            tr=Mock()
            tr.llm_translate.return_value='其中'
            repair(doc,{0:[r]},{0:[]},atlas,tr,1,lambda *args:None,[{}])
            self.assertTrue(r.pinned)
            self.assertIn('其中',doc[0].get_text())
            self.assertEqual(doc[0].rect,pdf.Rect(0,0,320,220))
            self.assertEqual(original,doc[0].get_pixmap(clip=clip,matrix=pdf.Matrix(5,5)).samples)

    def test_reserved_area_is_never_overwritten(self):
        with pdf.open() as doc, pdf.open() as atlas:
            page=doc.new_page()
            page.insert_text((40,100),'A protected sentence.')
            r=Region('plain text',page.rect,[next(native_rows(page))[0]],
                     size=11,source='A protected sentence.',error='文字区域重叠')
            tr=Mock()
            repair(doc,{0:[r]},{0:[page.rect]},atlas,tr,1,lambda *args:None,[{}])
            tr.llm_translate.assert_not_called()
            self.assertFalse(r.pinned)
            self.assertIn('protected',page.get_text())

    def test_overpainted_diacritic_stays_with_base(self):
        row = self.glyphs('The H¨older estimate')
        row[5].x = row[6].x
        region = Region('plain text', pdf.Rect(0,78,180,93), [row], size=10)
        self.assertEqual(tokenize(row,region),'The {M1} estimate')
        self.assertEqual(''.join(g.text for g in region.objects[0].glyphs),'H¨older')

    def test_italic_sentence_keeps_variables(self):
        with pdf.open() as doc:
            page=doc.new_page()
            page.insert_text((40,100),'[Assumption] For each x and any two different environments,',
                             fontname='tiit')
            page.insert_text((40,114),'the following proposition gives several examples.',fontname='tiit')
            rs,_=analyze(page,[('plain text',1,(35,85,420,120))])
            self.assertFalse(rs[0].error)
            self.assertIn('For each {M1} and any two',rs[0].source)
            self.assertEqual(''.join(g.text for g in rs[0].objects[0].glyphs),'x')

    def test_underbrace_requires_return_to_same_line(self):
        from object_layout import attached_limits
        first = self.glyphs('the series x')
        brace = Glyph('z',59,96,10,'CMEX10',pdf.Rect(59,96,72,99))
        limit = Glyph('k',64,105,7,'CMMI7',pdf.Rect(64,100,68,107))
        rest = self.glyphs(' and here')
        for g in rest:
            g.x += 72
            g.rect += (72,0,72,0)
        rows = [first,[brace],[limit],rest]
        rest[0].y=115
        self.assertEqual(len(list(attached_limits(rows,10))),4)
        rest[0].y=90
        self.assertEqual(len(list(attached_limits(rows,10))),1)
        self.assertTrue(brace.locked and limit.locked)

    def test_heading_line_not_a_fraction_rule(self):
        from object_layout import heading_rule
        row = self.glyphs('The first case. Then')
        region = Region('plain text', pdf.Rect(0,78,180,93), [row], size=10)
        line = pdf.Rect(0,91,90,91)
        self.assertTrue(heading_rule(region,line,90))
        region.objects.append(Vector('math',row[5:9],90))
        self.assertFalse(heading_rule(region,line,90))

    def test_shaded_listings_require_fixed_pitch(self):
        from inplace import listing_boxes
        for font in ['cour','helv']:
            with pdf.open() as doc:
                page=doc.new_page()
                for i in range(5):
                    y=100+12*i
                    page.draw_rect((55,y,277,y+12),color=None,fill=(.95,.95,.95))
                    page.insert_text((60,y+9),'example = calculate(some_data)',fontsize=9,fontname=font)
                self.assertEqual(bool(list(listing_boxes(page))),font=='cour')

    def test_overlapping_operator_and_limits_move_together(self):
        from object_engine import bind_overlaps
        upper = Vector('math',self.glyphs('∑'),100,ink=pdf.Rect(20,90,33,106))
        lower = Vector('math',self.glyphs('i=1'),108,ink=pdf.Rect(19,98,53,112))
        other = Vector('math',self.glyphs('y'),108,ink=pdf.Rect(100,98,113,112))
        r = Region('plain text',pdf.Rect(0,85,180,115),objects=[upper,lower,other],
                   source='Let {M1} {M2} equal {M3}.',size=10)
        draw=Mock()
        bind_overlaps(r,draw)
        self.assertEqual(r.source,'Let {M1} equal {M2}.')
        self.assertEqual(len(r.objects),2)
        self.assertEqual(r.objects[0].baseline,108)
        self.assertEqual(r.objects[0].glyphs,upper.glyphs+lower.glyphs)
        self.assertIs(r.objects[1],other)
        draw.assert_called_once_with(r.objects[0])

    def test_overlapping_ink_across_prose_cannot_be_merged(self):
        from object_engine import bind_overlaps
        objects=[Vector('math',self.glyphs(t),100,ink=pdf.Rect(20,90,33,106)) for t in ('x','y')]
        r=Region('plain text',pdf.Rect(0,85,180,115),objects=objects,
                 source='Let {M1} and {M2} be positive.',size=10)
        draw=Mock()
        bind_overlaps(r,draw)
        self.assertTrue(r.error)
        draw.assert_not_called()
        self.assertEqual(r.objects,objects)

    def test_article_or_pronoun_with_script_is_a_math_nucleus(self):
        for text in ['I2','A3','a²','Igt']:
            row=self.glyphs(text+' is fixed')
            if text!='a²':
                for g in row[1:len(text)]:
                    g.size=7
                    g.y+=2
            r=Region('plain text',pdf.Rect(0,78,180,93),[row],size=10)
            self.assertEqual(tokenize(row,r),'{M1} is fixed')
            self.assertEqual(''.join(g.text for g in r.objects[0].glyphs),text)

    def _rule_page(self,doc,repeat=False):
        from object_stream import rules
        page=doc.new_page()
        page.insert_text((30,80),'The result follows.')
        page.insert_text((30,160),'Preserved text.')
        page.draw_line((60,81),(79,81),width=.4)
        if repeat:
            page.draw_line((60,81),(79,81),width=.4)
        page.draw_line((60,161),(79,161),width=.4)
        page.clean_contents()
        row=next(native_rows(page))[0]
        line=next(rules(page))[1]
        obj=Vector('math',row[4:10],80,rules=[line])
        region=Region('plain text',pdf.Rect(28,67,155,85),[row],objects=[obj],size=11)
        return page,region

    def test_precise_replacement_removes_only_the_owned_rule(self):
        from object_stream import rules
        with pdf.open() as doc:
            page,r=self._rule_page(doc)
            before=origins(page)
            self.assertTrue(erase_complete_runs(page,[r]))
            self.assertFalse(check_erasure(before,page,[r]))
            self.assertEqual(page.get_text().strip(),'Preserved text.')
            self.assertEqual([round(b.y0) for b,_ in rules(page)],[161])

    def test_duplicate_rules_are_ambiguous(self):
        with pdf.open() as doc:
            page,r=self._rule_page(doc,repeat=True)
            original=page.read_contents()
            self.assertFalse(erase_complete_runs(page,[r]))
            self.assertEqual(page.read_contents(),original)

    def test_mismatched_stroke_width_keeps_the_original(self):
        with pdf.open() as doc:
            page,r=self._rule_page(doc)
            original=page.read_contents()
            r.objects[0].rules[0].width+=.1
            self.assertFalse(erase_complete_runs(page,[r]))
            self.assertEqual(page.read_contents(),original)
