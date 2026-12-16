"""Regression tests for page routing, editorial boundaries and local repairs."""
import unittest
from unittest.mock import patch

import pymupdf as pdf

from object_engine import scan_overlay, retry_stream
from object_layout import (Region, analyze, bibliography_state, prose_fonts, separate_stacks,
                           tokenize)
from object_typeset import origins
from object_vision import VisualRepair, segments
from test_object_vision import region


class Boundaries(unittest.TestCase):
    def test_author_initial_does_not_end_references(self):
        self.assertTrue(bibliography_state(False, [
            'References', '[1] Authors', 'John', 'M', 'Smith and January Jones.',
            '[2] A different title.']))

    def test_table_header_does_not_start_references(self):
        self.assertFalse(bibliography_state(False, [
            'geometry', 'references', '3DMCPOL', 'Monte Carlo', 'Cornet et al. (2010)']))

    def test_numbered_manuscript(self):
        self.assertTrue(bibliography_state(False, [
            'References', '28', 'TCCON.', 'Data', '29', 'Smith (2020).']))

    def test_lowercase_heading_with_evidence(self):
        self.assertTrue(bibliography_state(False, ['references', '[1] A. Author, 2001.']))

    def test_table_region_beats_heading(self):
        with pdf.open() as doc:
            page=doc.new_page()
            page.insert_text((40,100),'References')
            page.insert_text((40,200),'These are the results of our study.')
            rows,state=analyze(page,[('table',1,(30,80,500,120)),
                                     ('plain text',1,(30,177,410,215))])
            self.assertFalse(state)
            self.assertIn('results',rows[0].source)

    def test_report_unassigned_prose(self):
        with pdf.open() as doc:
            page=doc.new_page()
            page.insert_text((40,100),'Several English words outside all layout boxes.')
            audit={}
            analyze(page,[],audit=audit)
            self.assertEqual(len(audit['unassigned']),1)

    def test_scanned_layer_is_not_editable(self):
        with pdf.open() as doc:
            page=doc.new_page(width=300,height=400)
            page.insert_text((25,100),'Hidden OCR paragraph.',render_mode=3)
            self.assertFalse(scan_overlay(page))
            pix=pdf.Pixmap(pdf.csRGB,pdf.IRect(0,0,80,80),False)
            pix.clear_with(230)
            page.insert_image(page.rect,pixmap=pix,keep_proportion=False)
            self.assertTrue(scan_overlay(page))

    def test_stacked_lines_do_not_discard_outer_runs(self):
        rows=[]
        for y in [40,53,66,79,92,110,105,110,127,140,153,166]:
            line=region('Many independent words in this line.').rows[0]
            for g in line:
                g.y=y
                g.rect += (0,y-40,0,y-40)
            rows.append(line)
        src=Region('plain text',pdf.Rect(4,30,240,171),rows,size=10,error='多层或交错文字')
        blocks=separate_stacks(src,[],True)
        self.assertEqual([b.error for b in blocks],['','交错行局部保留',''])
        self.assertEqual([id(line) for b in blocks for line in b.rows],list(map(id,rows)))


class Glyphs(unittest.TestCase):
    def test_word_evidence_beats_font_name(self):
        r=region('Words inside ordinary sentences are often typeset using unusual font names and styles.')
        for g in r.rows[0]:
            g.font='VendorMathPackOne'
        self.assertEqual(prose_fonts([(r.rows[0],True)]),{'VendorMathPackOne'})
        self.assertFalse(prose_fonts([(r.rows[0][:7],True)]))

    def test_protect_numeric_braces_before_prompt(self):
        r=region('The {(003),(124)}–(010) bands are measured.')
        self.assertEqual(r.source,'The {M1} bands are measured.')
        self.assertEqual(''.join(g.text for g in r.objects[0].glyphs),'{(003),(124)}–(010)')

    def test_retain_symbols_hidden_in_ascii_fonts(self):
        r=region('The direction fu is measured.')
        i=r.source.index('fu')
        row=r.rows[0]
        row[i].font='AdvPi2'
        row[i+1].font='AdvEls-ent5'
        r.objects=[]
        self.assertEqual(tokenize(row,r),'The direction {M1} is measured.')

    def test_bad_operator_before_lowercase(self):
        for text in ['The change is þpδ here.', 'The variables ðr;θÞ appear.']:
            r=region(text)
            self.assertEqual(len(list(segments(r,0))),1)

    def test_untrusted_recognition_kept_as_original_object(self):
        r=region('The method ABCþDEF propagates waves.')
        obj=VisualRepair('unused','unused')
        def reject(home,cache,source,items,update):
            items[0].result='different symbols 1234'
            return 0
        with pdf.open() as doc,patch('object_vision.recognize',side_effect=reject):
            doc.new_page()
            obj.repair(doc,{0:[r]},{0:[]},None)
        self.assertFalse(r.error)
        self.assertEqual(r.source,'The method {M1} propagates waves.')
        self.assertEqual(''.join(g.text for g in r.objects[0].glyphs),'ABCþDEF')
        self.assertEqual(obj.report()['localGuards'],1)
        self.assertEqual(obj.report()['accepted'],0)

    def test_complete_run_edit_preserves_other_line(self):
        with pdf.open() as doc,pdf.open() as dst:
            p=doc.new_page()
            p.insert_text((35,100),'Editable paragraph.\nPreserve every glyph here.')
            rows,_=analyze(p,[('plain text',1,(30,87,330,105))])
            dst.insert_pdf(doc)
            self.assertTrue(retry_stream(p,dst,0,rows,origins(p)))
            self.assertEqual(dst[0].get_text().strip(),'Preserve every glyph here.')
            self.assertIn('Editable',p.get_text())

    def test_partial_run_edit_is_rejected(self):
        with pdf.open() as doc,pdf.open() as dst:
            p=doc.new_page()
            p.insert_text((35,100),'Editable paragraph.')
            rows,_=analyze(p,[('plain text',1,(30,87,330,105))])
            rows[0].rows[0]=rows[0].rows[0][:4]
            dst.insert_pdf(doc)
            self.assertFalse(retry_stream(p,dst,0,rows,origins(p)))
            self.assertEqual(dst[0].get_text(),p.get_text())
