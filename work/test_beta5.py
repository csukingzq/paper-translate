import unittest
import pymupdf as pdf

from document_structure import preflight
from object_engine import verified_subset
from object_layout import analyze, finish_rows
from object_vision import VisualRepair


class StructureTests(unittest.TestCase):
    def test_skipped_pages(self):
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((50,120),'References')
            page.insert_text((450,120),'13')
            page = doc.new_page()
            page.insert_text((60,110),'Parameter')
            page.insert_text((155,110),'References')
            page.insert_text((155,125),'A. Author, 2018')
            page = doc.new_page()
            page.insert_text((55,130),'Our method has a finite limit.')
            page.insert_text((55,720),'References')
            page = doc.new_page()
            page.insert_text((60,120),'[1] A. Author. A new result. 2011.')
            page.insert_text((60,160),'Appendix A')
            page.insert_text((60,180),'These observations provide a second test.')
            s = preflight(doc)
            self.assertEqual([x.decisions[0]['role'] for x in s[:3]],
                             ['contents','column','bibliography'])
            self.assertFalse(s[2].previous)
            self.assertTrue(s[3].previous)
            a = {}
            regions, _ = analyze(doc[3],[('plain text',1,(40,100,440,210))],s[3],audit=a)
            self.assertEqual(a['bibliographyRows'],1)
            self.assertIn('observations',regions[0].source)

    def test_copyright_and_contact_inside_prose(self):
        with pdf.open() as doc:
            p = doc.new_page()
            p.insert_text((30,90),'The new pump (Design ©) was installed for tests at the site.')
            p.insert_text((30,110),'Please send a request for the full data to mail@example.org.')
            p.insert_text((30,130),'© 2024 The Authors')
            p.insert_text((30,150),'This part must remain editable.')
            a = {}
            regions,_ = analyze(p,[('plain text',1,(20,70,500,165))],urls=True,audit=a)
            self.assertEqual(len(regions),2)
            self.assertNotIn('@',regions[0].source)
            self.assertEqual([''.join(g.text for g in o.glyphs) for o in regions[0].objects],
                             ['©','mail@example.org'])
            regions[-1].error='test'
            finish_rows(a,regions)
            self.assertEqual(a['rowCounts'],dict(translated=2,metadata=1,fallback=1))

    def test_orphan_requires_visual_agreement(self):
        with pdf.open() as doc:
            doc.new_page()
            p=doc.new_page()
            p.insert_text((30,115),'We repeated the experiment with the same equipment.')
            review = VisualRepair('unused','unused')
            audit = {}
            regions,_ = analyze(p,[],audit=audit,review=review.review)
            self.assertEqual(len(review.items),1)
            from object_vision import insert_intro
            c, = review.items
            c.result='Something else'
            insert_intro(c,regions,[])
            self.assertFalse(regions)
            c.result=c.raw
            insert_intro(c,regions,[])
            finish_rows(audit,regions)
            self.assertEqual(audit['rowCounts'],{'translated':1})
            self.assertEqual(audit['unassigned'],[])


class TransactionTests(unittest.TestCase):
    def test_joint_conflict(self):
        kept, _ = verified_subset(list(range(6)),lambda rs:not {0,4}.issubset(rs))
        self.assertEqual(kept,[0,1,2,3,5])

    def test_multiple_independent_failures(self):
        kept,_ = verified_subset(list(range(10)),lambda rs:not {1,8}.intersection(rs))
        self.assertEqual(kept,[0,2,3,4,5,6,7,9])

    def test_budget(self):
        kept, count = verified_subset(list(range(200)),lambda rs:False,6)
        self.assertEqual((kept,count),([],6))

class BibliographyEvidence(unittest.TestCase):
    def test_fragmented_opposite_column(self):
        with pdf.open() as doc:
            p=doc.new_page(width=600,height=750)
            for x,t in [(40,'Our data'),(145,'and'),(198,'the'),(243,'code.'),(318,'References')]:
                p.insert_text((x,80),t,fontsize=10)
            for i,name in enumerate(['Taylor','Abel','Johnson','Smith','McGee']):
                p.insert_text((318,100+i*27),name+', M. N. Experimental results. 2002.',fontsize=10)
                p.insert_text((329,112+i*27),'International Journal of Examples 2.',fontsize=10)
                p.insert_text((40,100+i*27),'All the measurements are archived.',fontsize=10)
            s=preflight(doc)[0]
            self.assertEqual(len(s.headings),1)
            self.assertGreater(s.gutter,0)

    def test_continuation_above_aligned_labels(self):
        with pdf.open() as doc:
            p=doc.new_page(width=600,height=750)
            for x,y,t in [(40,80,'References'),(40,104,'[1] Smith J. (2002).'),
                          (322,80,'Continuation of the previous paper.'),
                          (322,92,'Research Publications, 2004.'),
                          (310,104,'[3] Jones M. (2005).')]:
                p.insert_text((x,y),t,fontsize=10)
            boxes=[('plain text',1,b) for b in [(35,60,288,300),(306,60,556,300)]]
            a={}
            rs,_=analyze(p,boxes,preflight(doc)[0],audit=a)
            self.assertEqual(a['bibliographyRows'],5)
            self.assertFalse(rs)

class WrappedLinks(unittest.TestCase):
    def test_domain_and_path_continue_only_inside_region(self):
        with pdf.open() as doc:
            page = doc.new_page()
            for j,txt in enumerate(['The observations described in this paper are archived at https://',
                                    'www.example.org/data, and the errors at https://example.org/',
                                    'operational-data-products, last visited in January.']):
                page.insert_text((32,100+j*14), txt,fontsize=10)
            regions,_ = analyze(page,[('plain text',1,(28,85,490,144))],urls=True)
            self.assertEqual(len(regions),1)
            r=regions[0]
            parts=[''.join(g.text for g in o.glyphs) for o in r.objects]
            self.assertEqual(parts,['https://','www.example.org/data','https://example.org/',
                                    'operational-data-products'])
            self.assertNotIn('example',r.source)
            self.assertIn('last visited',r.source)

    def test_link_does_not_consume_ordinary_prose(self):
        with pdf.open() as doc:
            p=doc.new_page()
            p.insert_text((32,100),'The full data can be obtained on request at https://example.org/')
            p.insert_text((32,114),'and other pages maintained by the same institute.')
            regions,_=analyze(p,[('plain text',1,(29,85,520,125))],urls=True)
            self.assertIn('and other pages',regions[0].source)
