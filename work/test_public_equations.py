"""Optional offline regression on three public papers. Set PAPER_TEST_PDF_DIR to the
directory containing the original full PDFs named attention.pdf, batch.pdf and
residual.pdf. The real-engine suite below requires separate opt-in.
"""
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

import pymupdf

from legacy_equations import protect_equations

# Visual extents of displayed equations in original PDF points. Numbers, where
# present, sit outside the protected expression and are checked independently.
SAMPLES = [
    ("attention", "https://arxiv.org/pdf/1706.03762", 4,
     [(220, 465, 390, 491)], ["(1)"], "The two most commonly used"),
    ("batch", "https://proceedings.mlr.press/v37/ioffe15.pdf", 1,
     [(366, 245, 483, 276), (378, 624, 471, 634), (394, 707, 455, 718)], [],
     "is the training data set."),
    ("residual", "https://arxiv.org/pdf/1512.03385", 3,
     [(123, 626, 213, 644), (375, 264, 479, 282)], ["(1)", "(2)"],
     "are the input and output vectors"),
]


def signature(page, rect):
    # Include glyph IDs and origins, plus pixels for painted fraction rules.
    glyphs = [(c[1], c[2]) for span in page.get_texttrace() for c in span["chars"]
              if rect.contains(pymupdf.Point(c[2]))]
    return glyphs, page.get_pixmap(clip=rect, matrix=pymupdf.Matrix(2, 2)).samples


@unittest.skipUnless(os.getenv("PAPER_TEST_PDF_DIR"), "public PDF fixtures not configured")
class PublicDisplayTests(unittest.TestCase):
    def test_layout_and_prose_writeback(self):
        for name, url, page_no, expected, numbers, prose in SAMPLES:
            with self.subTest(paper=url, page=page_no):
                path = Path(os.environ["PAPER_TEST_PDF_DIR"]) / (name + ".pdf")
                with pymupdf.open(path) as source, pymupdf.open() as doc:
                    doc.insert_pdf(source, from_page=page_no-1, to_page=page_no-1)
                    page = doc[0]
                    layout = SimpleNamespace(names=["plain text", "isolate_formula"],
                              boxes=[SimpleNamespace(cls=0, conf=1., xyxy=tuple(page.rect))])
                    protect_equations(layout, page)
                    regions = [pymupdf.Rect(b.xyxy) for b in layout.boxes if b.cls == 1]
                    self.assertEqual(len(regions), len(expected))
                    checked = []
                    for target in expected:
                        matches = [r for r in regions if max(abs(x-y) for x,y in zip(r,target)) < 1.2]
                        self.assertEqual(len(matches), 1, target)
                        checked.append(matches[0])
                    for number in numbers:
                        hits = page.search_for(number)
                        self.assertTrue(hits)
                        for hit in hits:
                            self.assertFalse(any(r.intersects(hit) for r in regions))
                            checked.append(hit)
                    prior = [signature(page,r) for r in checked]
                    self.assertTrue(all(glyphs for glyphs, _ in prior))
                    text_box, = page.search_for(prose)
                    self.assertTrue(any(b.cls == 0 and pymupdf.Rect(b.xyxy).contains(text_box)
                                        for b in layout.boxes))
                    page.add_redact_annot(text_box)
                    page.apply_redactions(graphics=0, images=0)
                    page.insert_text((text_box.x0, text_box.y1-2), "Traduit.", fontsize=8)
                    with pymupdf.open(stream=doc.tobytes(), filetype="pdf") as out:
                        self.assertTrue(out[0].search_for("Traduit."))
                        self.assertFalse(out[0].search_for(prose))
                        self.assertEqual([signature(out[0],r) for r in checked], prior)


@unittest.skipUnless(os.getenv('PAPER_TEST_CONFIG') and os.getenv('PAPER_TEST_PDF_DIR'),
                     'requires explicit real translation service opt-in')
class RealEngineDisplayTests(unittest.TestCase):
    """Optional paid tests. Set PAPER_TEST_CONFIG to the engine config.
    Put the following original PDFs in PAPER_TEST_PDF_DIR:
    perelman.pdf https://arxiv.org/pdf/math/0211159
    ddpm.pdf https://arxiv.org/pdf/2006.11239
    grpo.pdf https://arxiv.org/pdf/2402.03300
    Only the selected public pages are sent for translation.
    """
    def test_ink_clearance(self):
        self.check_outputs('perelman', [(21, (171, 163, 440, 191)), (26, (141, 375, 469, 480))])

    def test_caption_only_fraction(self):
        self.check_outputs('ddpm', [(13, (110, 553, 430, 582))])

    def test_caption_only_multiline(self):
        self.check_outputs('grpo', [(29, (119, 188, 476, 257))])

    def check_outputs(self, name, cases):
        import tempfile
        import cli

        source = Path(os.environ['PAPER_TEST_PDF_DIR']) / (name + '.pdf')
        pages = ','.join(str(number) for number, _ in cases)
        with tempfile.TemporaryDirectory() as scratch, pymupdf.open(source) as original:
            result = cli.execute(dict(pdf=str(source), pages=pages, dataDir=scratch,
                                      configPath=os.environ['PAPER_TEST_CONFIG'], outputFormat='both'))
            for key in ('output', 'dual'):
                with pymupdf.open(result[key]) as doc:
                    self.assertEqual(len(doc), len(cases))
                    for index, (number, bounds) in enumerate(cases):
                        with self.subTest(mode=key, page=number):
                            src = original[number-1]
                            offset = src.rect.width if key == 'dual' else 0
                            page = doc[index]
                            self.assertAlmostEqual(page.rect.width, src.rect.width + offset, places=1)
                            self.assertRegex(page.get_text(clip=(offset, 0, page.rect.width,
                                                                page.rect.height)), r'[一-龥]')
                            clip = pymupdf.Rect(bounds)
                            def gray(p, box, dx=0):
                                return p.get_pixmap(matrix=pymupdf.Matrix(3, 3).pretranslate(-dx, 0),
                                                    clip=box,
                                                    colorspace=pymupdf.csGRAY).samples
                            a = gray(src, clip)
                            b = gray(page, clip + (offset, 0, offset, 0), offset)
                            self.assertEqual(len(a), len(b))
                            # Allow antialiasing and normalized rule strokes.
                            delta = sum(abs(x-y) for x,y in zip(a,b))
                            self.assertLess(delta, .04 * sum(255-x for x in a))
