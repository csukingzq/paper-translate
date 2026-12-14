"""Exercise the PDF writer boundary, including actual side-by-side Forms."""
from pathlib import Path
from types import SimpleNamespace as NS
import tempfile
import unittest

import pymupdf as fitz

import display_spacing as spacing
from legacy_equations import protect_equations


class DisplaySpacingTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / 'original.pdf'
        self.output = self.root / 'result.pdf'
        self.pairs = {1: [(fitz.Rect(40, 26, 121, 55), fitz.Rect(20, 57, 148, 90))]}

    @staticmethod
    def draw(doc, translated, blocked=False):
        page = doc.new_page(width=300, height=160)
        page.insert_font(fontname='helv')

        def text(x, y, string):
            return f'q BT/helv 12 Tf {x} {160-y} TD ({string})Tj ET Q'

        commands = [text(60, 37, 'x'), text(50, 51, 'd'), text(58, 51, 't'),
                    'q 48 119 25 1 re f Q', text(131, 45, '(1)'),
                    text(170, 59, 'Other column')]
        if translated:
            commands += [text(40, 59, 'Translation'), text(30, 77, 'a'),
                         'q 30 81 8 0.5 re f Q', text(30, 88, 'b')]
        else:
            commands.append(text(40, 69, 'Source'))
        if blocked:
            commands.append(text(35, 99, 'Next paragraph'))
        xref = doc.get_new_xref()
        doc.update_object(xref, '<<>>')
        doc.update_stream(xref, ' '.join(commands).encode('ascii'))
        page.set_contents(xref)

    def fixture(self, dual=False, blocked=False):
        with fitz.open() as source, fitz.open() as mono, fitz.open() as both:
            source.new_page()
            self.draw(source, False, blocked)
            self.draw(mono, True, blocked)
            source.save(self.source)
            if dual:
                page = both.new_page(width=600, height=160)
                page.show_pdf_page(fitz.Rect(0, 0, 300, 160), source, 1)
                page.show_pdf_page(fitz.Rect(300, 0, 600, 160), mono, 0)
                both.save(self.output)
            else:
                mono.save(self.output)

    def test_ink_collision_moves_whole_paragraph_preserving_display_and_number(self):
        for dual in (False, True):
            with self.subTest(dual=dual):
                self.fixture(dual)
                with fitz.open(self.output) as doc:
                    prior = doc[0].get_bboxlog()
                self.assertEqual(spacing.repair(self.source, [1], self.pairs, self.output, dual), 1)
                with fitz.open(self.output) as doc:
                    after = doc[0].get_bboxlog()
                    self.assertEqual(prior[:-4], after[:-4])
                    shifts = [b[1][1] - a[1][1] for a, b in zip(prior[-4:], after[-4:])]
                    self.assertGreater(min(shifts), 1)
                    self.assertLess(max(shifts)-min(shifts), .01)
                    self.assertTrue(doc[0].search_for('Translation'))
                self.assertEqual(spacing.repair(self.source, [1], self.pairs, self.output, dual), 0)

    def test_no_room_no_change(self):
        self.fixture(blocked=True)
        before = self.output.read_bytes()
        self.assertEqual(spacing.repair(self.source, [1], self.pairs, self.output, False), 0)
        self.assertEqual(before, self.output.read_bytes())

    def test_unfamiliar_streams_are_untouched(self):
        for data in [b'q q BT ET Q Q', b'q BT (a Q q b)Tj ET Q', b'BT /F 10 Tf ET']:
            self.assertIsNone(spacing._shift(data, {0: 4}))

    def test_product_limit_inside_detector_box_is_not_a_display(self):
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_text((120, 100), 'i=1', fontsize=7)
            layout = NS(names=['plain text', 'isolate_formula'], boxes=[
                NS(cls=1, xyxy=(60, 60, 190, 103), conf=.95),
                NS(cls=0, xyxy=(60, 110, 240, 130), conf=.95),
                NS(cls=0, xyxy=(265, 110, 390, 130), conf=.9)])
            self.assertEqual(protect_equations(layout, page), 0)
            self.assertEqual(len(spacing.neighbors(layout)), 1)

    def test_trailing_subscript_follows_ink_but_stops_before_next_column(self):
        group = {0}
        log = [('fill-text', fitz.Rect(*coords)) for coords in (
            (498, 210, 506, 220), (503, 215, 509, 222), (511, 212, 515, 220))]
        spacing._include_overhang(group, log, set(), fitz.Rect(108, 188, 504, 297))
        self.assertEqual(group, {0, 1})
        group = {0}
        spacing._include_overhang(group, log, {1}, fitz.Rect(108, 188, 504, 297))
        self.assertEqual(group, {0})
