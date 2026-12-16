import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf as pdf

from object_engine import copy_group
from object_layout import Region, analyze, finish_rows, native_rows, row_records
from object_stream import erase_complete_runs
from object_typeset import check_erasure, origins
from reading import protect_unreadable_math, clean, readable, Passage, add_reading, collect, portable, recover


class PageReading(unittest.TestCase):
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

    def test_preserve_link_and_braces(self):
        tr=Mock()
        tr.llm_translate.return_value='可从 {M1} 获取源代码。'
        item=Passage(0,pdf.Rect(),'The code is available at https://example.com/a','正文')
        recover(item,tr)
        self.assertNotIn('example.com',tr.llm_translate.call_args.args[0])
        self.assertIn('https://example.com/a',item.chinese)
        item=Passage(0,pdf.Rect(),'The set {A, B} is finite.','正文')
        tr.llm_translate.return_value='集合 {A, B} 是有限的。'
        recover(item,tr)
        self.assertIn('｛A, B｝',item.chinese)
        item=Passage(0,pdf.Rect(),'The set {A, {M1} is finite.','正文',objects=[object()])
        tr.llm_translate.return_value='集合 {A, {M1} 是有限的。'
        recover(item,tr)
        self.assertIn('｛A, {M1}',item.chinese)

    def test_never_claim_english_reply_as_translation(self):
        tr=Mock()
        tr.llm_translate.return_value='The same paragraph in English'
        item=Passage(0,pdf.Rect(),'A sentence to translate.','正文')
        recover(item,tr)
        self.assertTrue(item.failure)
        self.assertFalse(item.chinese)

    def test_bare_links_are_not_prose(self):
        with pdf.open() as src:
            page = src.new_page()
            page.insert_text((32,100),'www.example.org/papers')
            audit = {}
            regions,_ = analyze(page,[('plain text',1,(20,75,490,115))],urls=True,audit=audit)
            self.assertFalse(regions)
            self.assertEqual(audit['lines'][0]['role'],'metadata')
            self.assertFalse(readable('www.example.org/papers'))

    def test_opaque_math_travels_as_original_ink(self):
        with pdf.open() as src:
            page = src.new_page()
            page.insert_text((20,45),'x = y')
            row = next(native_rows(page))[0]
            item = Passage(0,page.rect,'We use x = \x7f here','正文')
            r = Region('text',page.rect,source='We use {M1} {M2} here',
                       objects=[SimpleNamespace(glyphs=row[:3]),SimpleNamespace(glyphs=row[3:])])
            protect_unreadable_math(page,r,item)
            self.assertEqual(item.text,'We use {M1} here')
            self.assertTrue(item.objects[0].png)
            tr = Mock()
            tr.llm_translate.return_value = '这里使用{M1}。'
            recover(item,tr)
            self.assertEqual(item.chinese,'这里使用{M1}。')
            r.rows = [row]
            r.source = '{M1} ='
            r.objects = [SimpleNamespace(glyphs=[row[0],row[-1]])]
            item = Passage(0,page.rect,'We use x = \x7f here','正文')
            protect_unreadable_math(page,r,item)
            self.assertFalse(item.objects)

    def test_scripts(self):
        self.assertEqual(portable('∑ᵢ₌₁ᵏ ϵ'), '∑_(i=1)^(k) ε')
        self.assertEqual(clean('a² + b² = c²'), 'a² + b² = c²')
        self.assertEqual(portable('𝐽、𝐹 与 𝛼'), 'J、F 与 α')
        self.assertEqual(portable('∗表注 ⋅'), '*表注 ·')
        self.assertEqual(portable('Kᵀ cm⁻¹ x₂'),'K^(T) cm^(−1) x_(2)')

    def test_reading_below_page_keeps_body_and_page_order(self):
        with pdf.open() as src, pdf.open() as out, pdf.open() as atlas:
            for i in range(3):
                src.new_page().insert_text((50,85),f'A passage to translate on page {i+1}.')
            out.insert_pdf(src)
            audits=[];plans={}
            for i,page in enumerate(src):
                a={'structure':{'previous':False}}
                rs,_=analyze(page,[('plain text',1,(30,65,550,96))],audit=a)
                rs[0].translated='中文正文。'
                if i!=1:
                    rs[0].error='保护区发生变化'
                finish_rows(a,rs)
                audits.append(a)
                plans[i]=rs
            result=add_reading(src,out,plans,atlas,audits,None,1,None,copy_group)
            self.assertEqual([r.page for r in result],[0,2])
            for i,p in enumerate(out):
                self.assertIn(f'page {i+1}',p.get_text())
                self.assertEqual('中文正文' in p.get_text(),i!=1)
                self.assertEqual(p.rect.height>src[i].rect.height,i!=1)
                self.assertEqual(p.get_pixmap(clip=src[i].rect).samples,
                                 src[i].get_pixmap().samples)

    def test_prose_above_display_math(self):
        with pdf.open() as src:
            page=src.new_page()
            page.insert_text((40,80),'The objective function is:')
            page.insert_text((70,102),'x + y')
            rows=list(row_records(native_rows(page)))
            rows[0]['role']='abandon'
            rows[1]['role']='isolate_formula'
            self.assertEqual(collect(page,[],dict(lines=rows))[0].rows,[0])
            rows[1]['role']='table'
            self.assertFalse(collect(page,[],dict(lines=rows)))

    def test_caption_and_reference_roles(self):
        with pdf.open() as src:
            p=src.new_page()
            p.insert_text((30,72),'Figure 2. Examples from the data.')
            p.insert_text((30,83),'The remaining caption is here.')
            p.insert_text((30,110),'Numeric table cells are excluded from translation.')
            p.insert_text((30,130),'A. First, B. Second, 2009. Journal of Science.')
            rows=list(row_records(native_rows(p)))
            rows[0]['role']='figure'
            rows[1]['role']='figure'
            rows[2]['role']='table'
            rows[3]['role']='bibliography'
            notes=collect(p,[],dict(lines=rows))
            self.assertEqual(len(notes),1)
            self.assertEqual(notes[0].rows,[0,1])
