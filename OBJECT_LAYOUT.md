# Native formula protection, Beta 2

Build with a clean CPython 3.12 interpreter using `python -I tools/build.py --beta`. The local macOS build has a separate bundle identifier and profile. On first use it reads the standard configuration if present. Future changes and document caches belong to the beta profile. It can reuse a compatible installed runtime. The dedicated beta engine pins PyMuPDF 1.28.2 because the paint callbacks depend on its low-level API.

The desktop option targets born-digital English papers translated to simplified Chinese. Set `objectLayout` to true to use it through the engine bridge. The existing translation path remains the default for requests that omit this flag.

## Data flow

1. The process boundary, provider configuration, rate limiter and per-document cache stay in place. The native route bypasses source font rewrites. BabelDOC and the structured layout wrapper provide candidate boxes. Text on skipped pages still informs bibliography and appendix detection.
2. `object_layout.py` uses glyph baselines, font features, spacing and two-dimensional position to group scripts, accents, fractions, operators and citations. `object_stream.py` identifies simple horizontal rules and solid stencils. Ambiguous structures can be left unchanged.
3. `object_vectors.py` collects native outlines and associated line paints. If extraction fails, it attempts to isolate original PDF drawing operations in a separate form. A failed rendered ink check can trigger a 600 dpi bitmap retry from an already isolated object.
4. `object_translate.py` marks protected content with ordered placeholders. Invalid responses trigger bounded retries and then sentence groups with local numbering. Failed sentences can stay in English. Invalid global numbering blocks the edit.
5. `object_typeset.py` fits translations to original anchors first. Adjacent paragraphs in one column may share whitespace within the group boundaries. Headers, figures, tables and display math constrain movement.
6. `object_engine.py` tests edits on disposable page copies. MuPDF filters remove text by original paint positions and remove only assigned line paints. The engine checks remaining glyphs, rendered objects and protected zones. A failed edit causes a rebuild from the original page, including withdrawal of dependent reflow. `object_links.py` relocates supported internal and web links.

## Verification

Run `python -m unittest discover -s work` in the engine environment. Set `PAPER_TEST_PDF_DIR` for real-document fixtures. The native layout unit tests do not require network access. For real translation, inspect both PDFs and the accompanying UTF-8 JSON.

- Page numbers are one-based. Areas are in PDF points from the top left. Compare `sourceArea` with `area` to check movement.
- `translatedRegions` includes `partialRegions`. A nonempty `reason` means the region stayed unchanged. Check `retainedCharacters` for partially retained sentences and `unchangedPages` for pages with no committed edit.
- Character counts use source letters and digits after removing protected placeholders. They measure processing coverage, not translation quality. Excluded content and undetected regions are outside the denominator.
- Check visual differences and text coverage separately. Retained English can yield a perfect pixel match. Detector boxes can include neighboring prose. Compare fixed boxes, native glyphs and enlarged crops before attributing a difference to formula damage.

Unfamiliar encodings or layouts can lead to grouping errors. Outlined math may not be searchable. English inside protected objects can remain visible. Page-range exports can only preserve internal links to included pages.
