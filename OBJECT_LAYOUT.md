# Native formula protection, 0.3.2

When a prose box ends early, contiguous unassigned lines can form a new paragraph if their font, size, spacing and column edges agree with the preceding body text. Protected zones remain excluded. The recovered regions go through the same translation, placement and erasure checks as other prose.

Build with a clean CPython 3.12 interpreter using `python -I tools/build.py`. The engine pins PyMuPDF 1.28.2 because the paint callbacks depend on its low-level API. Desktop exports save only the selected PDFs beside their source. Diagnostic reports are available through the engine when `besideSource` is disabled.

The desktop option targets born-digital English papers translated to simplified Chinese. Set `objectLayout` to true to use it through the engine bridge. The existing translation path remains the default for requests that omit this flag.

## Data flow

1. The process boundary, provider configuration, rate limiter and per-document cache stay in place. The native route bypasses source font rewrites. BabelDOC and the structured layout wrapper provide candidate boxes. Text on skipped pages still informs bibliography and appendix detection.
2. `object_layout.py` uses glyph baselines, font features, spacing and two-dimensional position to group scripts, accents, fractions, operators and citations. `object_stream.py` identifies simple horizontal rules and solid stencils. Ambiguous structures can be left unchanged.
3. `object_vectors.py` collects native outlines and associated line paints. If extraction fails, it attempts to isolate original PDF drawing operations in a separate form. A failed rendered ink check can trigger a 600 dpi bitmap retry from an already isolated object.
4. `object_translate.py` marks protected content with ordered placeholders. Invalid responses trigger bounded retries and then sentence groups with local numbering. Failed sentences can stay in English. Invalid global numbering blocks the edit.
5. `object_typeset.py` fits translations to original anchors first. Adjacent paragraphs in one column may share whitespace within the group boundaries. Headers, figures, tables and display math constrain movement.
6. `object_engine.py` tests edits on disposable page copies. MuPDF filters remove text by original paint positions and remove only assigned line paints. The engine checks remaining glyphs, rendered objects and protected zones. A failed edit causes a rebuild from the original page, including withdrawal of dependent reflow. `object_links.py` relocates supported internal and web links.

When the sanitizer touches unrelated glyphs, the engine retries with complete
text-show operations. A disposable copy tags single line strokes and text runs
with separate probe colours. A formula rule must match one transformed line
by its endpoints and stroke width. Replacing its paint operator with the PDF
end-path operator keeps subsequent strokes independent. Ambiguous matches
reject the transaction. Probe colours never enter the exported file.

## Verification

Run `python -m unittest discover -s work` in the engine environment. Set `PAPER_TEST_PDF_DIR` for real-document fixtures. The native layout unit tests do not require network access. For real translation, inspect both PDFs and the accompanying UTF-8 JSON.

- Page numbers are one-based. Areas are in PDF points from the top left. Compare `sourceArea` with `area` to check movement.
- `translatedRegions` includes `partialRegions`. A nonempty `reason` means the region stayed unchanged. Check `retainedCharacters` for partially retained sentences and `unchangedPages` for pages with no committed edit.
- Character counts use source letters and digits after removing protected placeholders. They measure processing coverage, not translation quality. Excluded content and undetected regions are outside the denominator.
- Check visual differences and text coverage separately. Retained English can yield a perfect pixel match. Detector boxes can include neighboring prose. Compare fixed boxes, native glyphs and enlarged crops before attributing a difference to formula damage.

Unfamiliar encodings or layouts can lead to grouping errors. Outlined math may not be searchable. English inside protected objects can remain visible. Page-range exports can only preserve internal links to included pages.

## Layout analysis and visual checks

- Layout analysis tracks evidence from English word runs and physical lines.
  It keeps conflicting stacks in place when adjacent text can be edited
  independently. Check `pageAudit[].unassigned` for candidate omissions and
  `scanPages` for full-page images with a hidden text layer. Scan pages stay
  unchanged in this path. Use the separate scan engine to process them.
- MinerU can confirm hypotheses about suspicious symbols. A bounded unresolved
  span may still be carried as its original PDF glyphs. Check
  `vision.localGuards` separately from `vision.accepted`. Never use the OCR
  text as the formula to draw. Both paths retain the vector and ink checks.
- If sanitization moves unrelated ink, the renderer can retry complete text
  operators on a scratch page. Probe colors are restricted to that scratch
  document. A whole run must belong to one side of the edit boundary.
  `pageAudit[].streamRepair` records a successful retry.
- Always compare the unassigned rows, retained regions and unchanged pages
  together. When translating selected pages, a previous table of references
  can still be confused with the start of the bibliography. Body paragraphs
  containing copyright symbols can also be filtered out.

## Document structure

- `document_structure.preflight` reads text lines across the entire document
  before processing any selection. It retains section decisions, baseline
  positions and estimated gutters. The current page and one page of lookahead
  provide context. A table cell or contents entry cannot activate bibliography
  protection solely by containing the word References.
- `pageAudit[].structure` records heading decisions on requested pages.
  `lines` maps each nonempty extracted row to an area, role and optional
  zero-based region index within that page. A translated or partial role
  describes the containing region. It cannot certify individual words.
  Missing text layers, content inside figures and misidentified sections
  still require independent checks. A clean line count alone is insufficient.
- Inline copyright and trademark symbols, links and email addresses can be
  carried as original glyph objects. Standalone legal and contact notices
  separate editable runs. Unassigned prose outside detected blocks can be
  recovered on visual agreement. Table, figure and scan ink stays protected.
- On a failed composite, try progressively smaller sets on scratch pages,
  including the previously accepted regions in each trial. Discard the trial
  page and rebuild on the output document. Repeat all final checks. Each
  isolation step has a limit of 32 trials. This greedy procedure need not
  find the largest possible subset. `transactions` records local rejections.
- Regression fixtures should include cross-page heading disambiguation,
  adjacent locked and editable rows, interaction failures and a comparison
  of selected pages against their counterparts in whole-document output.
  Compare the source text and rendered pages as well as coverage. Coverage
  excludes anything that never entered a translation candidate.

### Citation boundaries

The engine adds
independent evidence from repeated author entries with hanging indents,
protects indented citation continuations before the first right-column
number, and recognises domain names and paths carried over a physical
line break within one region. Links still use native glyphs. A broken
URI across two unrelated regions is not reassembled.

## In-place recovery

Use `python -I tools/build.py --local` on macOS to build the separately identified test app.
On first use it reads connection settings from the installed profile. It stores its own
preferences in Application Support/Paper Translate 0.3.2.

After fitting the paragraph, the engine tries adjacent free space. For rejected prose,
`inplace.py` tries editing only baseline words between frozen formula anchors.
The trial must preserve unrelated glyphs and pixels. Neither path appends text
below a page. A monolingual page must keep its source dimensions. Bilingual
exports place the original and translated pages side by side at the same height.

`pinnedRegions` counts local edits. `verifiedObjects` counts moved expressions
and references compared against isolated source outlines. A spatial comparison
checks for local loss or displaced strokes even when total ink mass is unchanged.
It cannot detect a source glyph that was never associated with the object.
Use `reviewPages`, `uncoveredRegions` and `uncoveredLines` to locate suspected
gaps. These heuristics do not certify completeness or mathematical correctness.
