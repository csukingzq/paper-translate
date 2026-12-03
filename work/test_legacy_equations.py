from types import SimpleNamespace as NS
import unittest
import pymupdf
from legacy_equations import equation_regions, protect_equations


class LegacyEquationTest(unittest.TestCase):
    def test_reversed_fraction_runs_between_prose_and_equation_number(self):
        spans = []
        def add(text, font, x, y, width):
            spans.append(dict(text=text, font=font, origin=(x,y), size=10,
                              bbox=(x,y-8,x+width,y+2)))
        add('where ', 'TimesNewRoman', 5, 32, 24)
        add(')', 'TimesNewRoman', 63, 32, 4)
        add('=', 'Symbol', 54, 32, 6)
        add('y', 'TimesNewRoman,Italic', 44, 38, 5)
        add('1', 'TimesNewRoman', 44, 26, 4)
        add('(A.1)', 'TimesNewRoman', 80, 32, 16)
        fonts = ['Symbol', 'TimesNewRoman,Italic']
        page = NS(get_fonts=lambda: [(0,0,0,f) for f in fonts],
                  get_text=lambda *args, **kwargs: {'blocks':[{'lines':[{'spans':spans}]}]})
        region, = equation_regions(page)
        self.assertEqual(tuple(region), (44,18,67,40))
        layout = NS(names=['plain text','isolate_formula'],
                    boxes=[NS(cls=0,conf=.8,xyxy=(0,10,100,50))])
        self.assertEqual(protect_equations(layout,page),1)
        prose = [pymupdf.Rect(b.xyxy) for b in layout.boxes if b.cls==0]
        self.assertTrue(all((rect & region).is_empty for rect in prose))
        self.assertTrue(any((10,31) in rect for rect in prose))
        self.assertTrue(any((82,31) in rect for rect in prose))
        add('adjacent prose', 'TimesNewRoman', 43, 29, 25)
        self.assertEqual(equation_regions(page),[])

    def test_display_regions_in_native_pdfs_and_stub_outputs(self):
        for variant in ('centered', 'aligned', 'mixed', 'columns'):
            with self.subTest(variant=variant), pymupdf.open() as doc:
                page = doc.new_page(width=520, height=420)
                page.insert_text((30, 45), 'Samples: 12.5, 3 and 8.')
                page.insert_text((30, 72), 'We set x = 2 in this experiment.')
                page.insert_text((30, 175), 'Results follow.')
                if variant == 'mixed':
                    for x,y,text,font,size in [(222,115,'=', 'helv',12),
                                               (242,110,'1','tiro',9),
                                               (242,122,'y','tiit',10),
                                               (201,115,'x','tiit',12),
                                               (208,109,'2','tiro',8)]:
                        page.insert_text((x,y),text,fontname=font,fontsize=size)
                    page.draw_line((238,113),(251,113))
                else:
                    page.insert_text((90 if variant == 'columns' else 201,115),'x = y + 2')
                if variant == 'aligned':
                    page.insert_text((201,140),'z = x - 1')
                if variant == 'columns':
                    page.insert_text((310,115),'The second column continues.')
                page.insert_text((400,140 if variant == 'aligned' else 115),'(A.2)')
                doc = page.parent
                layout = NS(names=['plain text','isolate_formula'],
                            boxes=[NS(cls=0,conf=.8,xyxy=tuple(page.rect))])
                self.assertEqual(protect_equations(layout,page), 2 if variant=='aligned' else 1)
                guards = [pymupdf.Rect(b.xyxy) for b in layout.boxes if b.cls==1]

                def glyphs(page):
                    return [(c['c'],tuple(c['origin'])) for b in page.get_text('rawdict')['blocks']
                            for line in b.get('lines',[]) for s in line['spans'] for c in s['chars']
                            if any(g.contains(pymupdf.Point(c['origin'])) for g in guards)]

                original = glyphs(page)
                self.assertGreaterEqual(len(original), 5)
                for block in page.get_text('dict')['blocks']:
                    for line in block.get('lines',[]):
                        for span in line['spans']:
                            if any(word in span['text'] for word in ('Samples','experiment','column','(A.2)')):
                                self.assertTrue(all(not g.intersects(span['bbox']) for g in guards))
                # Deterministic output at the layout boundary. Replace one prose
                # line selected from plain-text boxes, then serialize and reopen.
                prose = page.search_for('Results follow.')[0]
                self.assertTrue(any(b.cls==0 and pymupdf.Rect(b.xyxy).contains(prose) for b in layout.boxes))
                page.add_redact_annot(prose)
                page.apply_redactions(graphics=0,images=0)
                page.insert_text((30,175),'Translated.')
                with pymupdf.open(stream=doc.tobytes(),filetype='pdf') as output:
                    self.assertEqual(glyphs(output[0]),original)
                    self.assertTrue(output[0].search_for('Translated.'))
                    self.assertFalse(output[0].search_for('Results follow.'))
