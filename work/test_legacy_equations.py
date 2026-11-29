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
