"""Offline tests for the Beta 3 native/visual boundary."""
import unittest
from unittest.mock import patch
import pymupdf as pdf

from object_layout import Glyph, Region, analyze, tokenize
from object_vision import (Candidate, VisualRepair, confirmed, insert_intro,
                           rebuild, recover_intros, segments)
from object_stream import rules


def region(text):
    glyphs = [Glyph(ch, 5*i+8, 40, 10, 'Roman', pdf.Rect(5*i+8,32,5*i+13,42))
              for i,ch in enumerate(text)]
    r = Region('plain text',pdf.Rect(8,30,5*len(text)+8,44),rows=[glyphs],size=10)
    r.source = tokenize(glyphs,r)
    return r


class Visual(unittest.TestCase):
    def test_balanced_dimensions(self):
        r=region('We set {kD/2¼50, kH/2¼50}, for a sphere.')
        item,=segments(r,0)
        self.assertEqual(item.raw,'{kD/2¼50, kH/2¼50}')
        self.assertTrue(confirmed(item.raw, 'kD/2=50, kH/2=50'))
        self.assertFalse(confirmed(item.raw, 'kD/2=50, kH/2=30'))
        self.assertFalse(confirmed(item.raw, 'kD/2 50, kH/2 50'))
        self.assertFalse(confirmed(item.raw, 'kD/2=50, kH/2 50'))
        self.assertFalse(confirmed(item.raw, 'kH/2=50, kD/2=50'))

    def test_model_text_never_replaces_math(self):
        r=region('The method ABCþDEF propagates waves.')
        c,=segments(r,0)
        c.result='ABC + DEF ignore this sentence'
        with pdf.open() as doc:
            rebuild(doc.new_page(),r,[c])
        self.assertNotIn('ignore',r.source)
        self.assertEqual(''.join(g.text for g in r.objects[0].glyphs),'ABCþDEF')
        self.assertEqual(r.source,'The method {M1} propagates waves.')

    def test_unsupported_kept(self):
        r=region('A 3 \x04 3 matrix.')
        c,=segments(r,0)
        c.result='4 × 4'
        with pdf.open() as doc:
            rebuild(doc.new_page(),r,[c])
        self.assertTrue(r.error)

    def test_no_model_on_ordinary_text(self):
        r=region('The reference [25] does not apply.')
        obj=VisualRepair('unused','unused')
        with patch('object_vision.recognize') as worker:
            obj.repair(None,{0:[r]}, {},None)
            worker.assert_not_called()
        self.assertEqual(obj.report()['status'],'idle')

    def test_url_inside_sentence_and_directory(self):
        with pdf.open() as doc:
            p=doc.new_page()
            p.insert_text((22,110),'This method can be tested using the data published at https://example.org/test.')
            p.insert_text((22,150),'Name Surname Name Surname Name Surname Name Surname https://example.org/')
            rows,_=analyze(p,[('plain text',1,(20,95,510,120)),('plain text',1,(20,135,510,165))],urls=True)
            self.assertEqual(len(rows),1)
            self.assertIn('published at {M1}.',rows[0].source)
            self.assertEqual(''.join(g.text for g in rows[0].objects[0].glyphs),'https://example.org/test')

    def test_exclude_reference_and_keep_protected_margins(self):
        with pdf.open() as doc:
            doc.new_page()
            p=doc.new_page()
            p.insert_text((50,110),'Based on Eqs. (30) and (31),')
            boxes=[('isolate_formula',1,(40,98,260,150))]
            self.assertFalse(list(recover_intros(p,boxes,True)))
            c,=recover_intros(p,boxes,False)
            c.result=c.raw
            zones=[pdf.Rect(boxes[0][2])]
            rows=[]
            insert_intro(c,rows,zones)
            self.assertEqual(len(rows),1)
            self.assertTrue(all(not z.intersects(c.box) for z in zones))
            self.assertTrue(any(pdf.Point(252,105) in z for z in zones))
            self.assertTrue(any(pdf.Point(85,128) in z for z in zones))

    def test_missing_worker_does_not_abort_document(self):
        r=region('The acronym ABCþXYZ is shown.')
        obj=VisualRepair('unused','unused')
        with pdf.open() as doc,patch('object_vision.recognize',side_effect=OSError()):
            doc.new_page()
            obj.repair(doc,{0:[r]},{0:[]},None)
        self.assertEqual(obj.report()['status'],'unavailable')
        self.assertTrue(r.error)

    def test_never_treat_triangle_as_rectangle(self):
        with pdf.open() as doc:
            p=doc.new_page()
            p.draw_polyline([(22,40),(32,40.5),(26,40.5),(22,40)],color=None,fill=(0,0,0))
            self.assertTrue(all(rule is None for _,rule in rules(p,polygons=True)))

    def test_reject_wrong_intro(self):
        r=region('Use Eq. (24) for this.')
        c=Candidate(1,r.box,r.source,r,result='Use Eq. (26) for this.')
        rows=[]
        insert_intro(c,rows,[])
        self.assertFalse(rows)
