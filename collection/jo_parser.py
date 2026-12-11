"""
Journal Officiel PDF -> Markdown, French and Arabic, without OCR.

One parser for both editions. The text stream of these PDFs cannot be trusted
(above all in Arabic), so everything is rebuilt from the position of each character:

  * Arabic numbers are stored right-to-left («٣٢٠٢» is 2023), with Arabic-Indic codes
    for the Latin digits the page shows, and «رقم 24-108» is drawn as "108-24"
  * one visual line comes in many fragments, sometimes out of order; some 2025-2026
    files store whole lines reversed
  * ligatures / presentation forms (ﳌ, ﰲ, ﻻ, ﬁ), multi-letter ligatures split into
    zero-width pieces, justification spaces drawn inside letters

Pipeline (same for both languages, only the reading direction changes):
  1. characters with their box and baseline (rawdict)
  2. ruled tables (find_tables) -> HTML tables with rowspan/colspan
  3. characters -> visual lines (same baseline)
  4. column gutter -> right / left / full-width pieces
  5. each line ordered by x; in Arabic lines, digit and Latin runs flipped back to
     left-to-right and brackets mirrored (a minimal visual -> logical bidi)
  6. reading order: Arabic right column then left, French left then right,
     between full-width elements
  7. side-by-side blocks (signatures) -> one-row tables, one cell per signer
  8. paragraphs, headings, bold, articles, French de-hyphenation -> Markdown,
     with <!-- page: N --> before each gazette page

Usage:
  python collection/jo_parser.py data/raw/ar/2024/A2024019.pdf          # -> data/md/ar/2024/A2024019.md
  python collection/jo_parser.py data/raw/fr/2024/F2024019.pdf out.md
In code:
  from jo_parser import convert            # convert(pdf, out_md) -> stats dict (used by notebooks/parse_all.ipynb)
"""
import html
import re
import statistics
import sys
import time
import traceback
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import pymupdf

BOLD = 0.7               # share of bold characters for a line/paragraph to count as bold
HEADER_Y = 60            # running header (JO title, issue no., dates, page no.) sits above this
SKIP_FIRST_PAGE = True   # page 1 is the cover (subscription prices, address)

# Reading direction of the document being parsed. Lines whose direction cannot be told
# from their letters (only digits / punctuation) follow it. Set by parse_pdf(); every
# worker process parses one document at a time, so a module-level value is safe.
_DOC_RTL = True

# ---------------------------------------------------------------- character classes
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
MIRROR = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{", "<": ">", ">": "<", "«": "»", "»": "«"}
# Characters that stay INSIDE a left-to-right number in an Arabic line: 4.296.870,50 / 5% / 12°.
# '-', '–' and '/' are NOT in the list on purpose: the gazette's typesetting treats them
# as right-to-left separators, so «رقم 24-108» is drawn as "108-24" and each digit group
# must be flipped on its own (checked against the French edition: décret n° 24-108).
SEPARATORS = set(".,:%°+×'’")
TATWEEL = "ـ"
AR_MARKS = "ً-ْ"


def ctype(c: str) -> str:
    """L = Latin letter, D = digit, S = number separator, W = space, R = Arabic, O = other."""
    if c.isspace():
        return "W"
    if c.isdigit():                     # covers ASCII and Arabic-Indic digits
        return "D"
    if c in SEPARATORS:
        return "S"
    name = unicodedata.name(c, "")
    if "LATIN" in name:
        return "L"
    if "ARABIC" in name or c == TATWEEL:
        return "R"
    return "O"


@dataclass
class Ch:
    c: str          # the character, with any combining marks (shadda...) already attached
    x0: float
    x1: float
    y: float        # baseline
    size: float
    bold: bool

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2


# ---------------------------------------------------------------- 1. characters
def page_chars(page) -> list[Ch]:
    out = []
    for block in page.get_text("rawdict")["blocks"]:
        if block.get("type", 0) != 0:
            continue
        for line in block["lines"]:
            if abs(line["dir"][1]) > 0.1:            # rotated text (rare, margins): ignored
                continue
            for span in line["spans"]:
                bold = bool(span["flags"] & 16) or "bold" in span["font"].lower()
                first = True
                for ch in span["chars"]:
                    c = ch["c"]
                    x0, _, x1, _ = ch["bbox"]
                    # harakat / shadda, and the extra letters of a multi-letter ligature glyph
                    # (PyMuPDF gives them zero width: 'لمج' = 'ل' + 'م'(w=0) + 'ج'(w=0)):
                    # glue them to the previous character, they have no position of their own
                    if not first and out and (unicodedata.category(c) == "Mn" or x1 - x0 < 0.01):
                        if c not in out[-1].c[1:] or unicodedata.category(c) != "Mn":   # bold overprint doubles marks
                            out[-1].c += c
                        continue
                    first = False
                    if unicodedata.category(c) == "Mn":
                        continue
                    out.append(Ch(c, x0, x1, ch["origin"][1], span["size"], bold))
    return out


# ---------------------------------------------------------------- 3. visual lines
def cluster_lines(chars: list[Ch]) -> list[list[Ch]]:
    chars = sorted(chars, key=lambda c: c.y)
    lines, cur = [], []
    for c in chars:
        if cur and c.y - cur[0].y > 0.35 * max(c.size, cur[0].size):
            lines.append(cur)
            cur = []
        cur.append(c)
    if cur:
        lines.append(cur)
    return lines


# ---------------------------------------------------------------- 5. one line -> logical text
def render_line(chars: list[Ch]) -> list[tuple[str, bool]]:
    """Visual characters -> logical (text, bold) tokens."""
    if not chars:
        return []
    n_ar = sum(ctype(c.c[0]) == "R" for c in chars)
    n_lat = sum(ctype(c.c[0]) == "L" for c in chars)
    rtl = n_ar > n_lat or (n_ar == n_lat and _DOC_RTL)
    # a space drawn entirely inside a letter's box is a justification artefact, not a word
    # break: «الماد ة» -> «المادة». Real spaces in tight lines overlap a letter only partly.
    letters = [c for c in chars if not c.c.isspace()]
    chars = [c for c in chars if not c.c.isspace() or not any(
        min(c.x1, o.x1) - max(c.x0, o.x0) >= 0.95 * (c.x1 - c.x0) for o in letters)]
    seq = sorted(chars, key=lambda c: -c.cx if rtl else c.cx)

    # insert spaces where the PDF has a visible gap but no space character
    toks: list[list] = []
    for i, c in enumerate(seq):
        if toks:
            prev = seq[i - 1]
            gap = (prev.x0 - c.x1) if rtl else (c.x0 - prev.x1)
            # where the script changes (digit <-> Arabic letter) a small gap is already a space:
            # «في19» / «29جانفي» have a visible gap but no space character
            t1, t2 = ctype(prev.c[0]), ctype(c.c[0])
            limit = 0.12 if {t1, t2} in ({"D", "R"}, {"L", "R"}) else 0.28
            if gap > limit * c.size and not c.c.isspace() and not prev.c.isspace():
                toks.append([" ", c.bold])
        toks.append([c.c, c.bold])

    if rtl:
        types = [ctype(t[0][0]) for t in toks]
        out, i, n = [], 0, len(toks)
        while i < n:
            if types[i] in "LD":
                j = i
                while j + 1 < n:
                    nt = types[j + 1]
                    if nt in "LDS":
                        j += 1
                    elif nt == "W":
                        k = j + 1
                        while k < n and types[k] == "W":
                            k += 1
                        # a space stays inside a run between two Latin letters ("Eni Algeria")
                        # or inside a thousands-grouped amount ("296 870 000"): the group just
                        # read (the visually-right one) has exactly 3 digits
                        group = 0
                        while j - group >= i and types[j - group] == "D":
                            group += 1
                        if k < n and ((types[k] == "L" and types[j] == "L")
                                      or (types[k] == "D" and group == 3 and k == j + 2)):
                            j = k
                        else:
                            break
                    else:
                        break
                while types[j] in "SW":                       # a run ends on a letter or digit
                    j -= 1
                out.extend(reversed(toks[i:j + 1]))
                i = j + 1
            else:
                t = toks[i]
                out.append([MIRROR.get(t[0], t[0]), t[1]])
                i += 1
        toks = out

    res = []
    for c, b in toks:
        c = unicodedata.normalize("NFKC", c).translate(AR_DIGITS).replace(TATWEEL, "")
        if c:
            res.append((c, b))
    return res


def tokens_text(toks) -> str:
    return re.sub(r"\s+", " ", "".join(c for c, _ in toks)).strip()


def tokens_markdown(toks) -> str:
    """Wrap bold runs in ** **, keeping spaces outside the markers."""
    parts, cur, cur_b = [], [], None
    for c, b in toks + [("", None)]:
        if b != cur_b and cur:
            s = "".join(cur)
            if cur_b and s.strip():
                lead = s[: len(s) - len(s.lstrip())]
                trail = s[len(s.rstrip()):]
                s = f"{lead}**{s.strip()}**{trail}"
            parts.append(s)
            cur = []
        cur_b = b
        cur.append(c)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


# ---------------------------------------------------------------- 2. tables
def cell_text(cell, tchars: list[Ch]) -> str:
    """Text of one cell, HTML-escaped. Separate entries (names, bullet items) -> <br>,
    a sentence wrapped over two lines -> a space."""
    cx0, cy0, cx1, cy1 = cell
    cc = [c for c in tchars if cx0 <= c.cx <= cx1 and cy0 <= c.y <= cy1 + 2]
    text, prev_y = "", None
    for line in sorted(cluster_lines(cc), key=lambda l: l[0].y):
        s = tokens_text(render_line(line))
        if not s:
            continue
        size = max(c.size for c in line)
        if prev_y is not None:
            far = line[0].y - prev_y > 1.9 * size
            text += "<br>" if far or re.match(r"^[–\-•]", s) else " "
        text += html.escape(s, quote=False)
        prev_y = line[0].y
    return text


def table_html(t, tchars: list[Ch], rtl: bool) -> str:
    """A real table: HTML with rowspan/colspan, so merged cells stay merged.

    Markdown pipe tables cannot merge cells, so the gazette's two-level headers
    («الباب 3» over «رخص الالتزام | اعتمادات الدفع») would lose their structure.
    Markdown renderers accept an HTML block as is. Arabic tables get dir="rtl" and
    their cells are written right to left, so the table reads like the page.
    """
    full = max(t.rows, key=lambda r: sum(c is not None for c in r.cells))
    col_mid = [(c[0] + c[2]) / 2 for c in full.cells if c is not None]
    row_mid = [(r.bbox[1] + r.bbox[3]) / 2 for r in t.rows]

    grid, seen, head_rows = [], set(), 1
    for r, row in enumerate(t.rows):
        cells = []
        for cell in row.cells:
            if cell is None:                                   # covered by a merged cell
                continue
            k = tuple(round(v, 1) for v in cell)
            if k in seen:                                      # a merged cell reported twice
                continue
            seen.add(k)
            cx0, cy0, cx1, cy1 = cell
            colspan = max(1, sum(cx0 - 1 <= m <= cx1 + 1 for m in col_mid))
            rowspan = max(1, sum(cy0 - 1 <= m <= cy1 + 1 for m in row_mid))
            if r == 0:                    # a header cell spanning 2 rows -> 2 header rows
                head_rows = max(head_rows, rowspan)
            cells.append((cx0, colspan, rowspan, cell_text(cell, tchars)))
        cells.sort(key=lambda c: -c[0] if rtl else c[0])      # reading order of the row
        grid.append(cells)
    if head_rows >= len(grid):
        head_rows = 1

    def tr(cells, tag):
        out = []
        for _, colspan, rowspan, text in cells:
            span = (f' colspan="{colspan}"' if colspan > 1 else "") + \
                   (f' rowspan="{rowspan}"' if rowspan > 1 else "")
            out.append(f"<{tag}{span}>{text}</{tag}>")
        return "<tr>" + "".join(out) + "</tr>"

    lines = [f'<table dir="{"rtl" if rtl else "ltr"}">', "<thead>"]
    lines += [tr(cells, "th") for cells in grid[:head_rows]]
    lines += ["</thead>", "<tbody>"]
    lines += [tr(cells, "td") for cells in grid[head_rows:]]
    lines += ["</tbody>", "</table>"]
    return "\n".join(lines)                    # no blank line inside: one Markdown HTML block


def page_tables(page, chars: list[Ch], stats: dict):
    """Ruled tables as (bbox, html); returns the chars left for the body."""
    try:
        if len(page.get_drawings()) < 4:              # no rules -> no table; find_tables is slow
            return [], chars
        found = page.find_tables().tables
    except Exception as e:                             # a broken drawing must not kill the page
        stats["warnings"].append(f"p{page.number + 1}: table detection failed: {e}")
        return [], chars
    tables, used = [], set()
    for t in found:
        try:
            if t.row_count < 2 and t.col_count < 2:    # boxed heading or page frame, not a table
                continue
            x0, y0, x1, y1 = t.bbox
            inside = [i for i, c in enumerate(chars) if x0 <= c.cx <= x1 and y0 <= c.y <= y1 + 2]
            if not inside:
                continue
            tchars = [chars[i] for i in inside]
            rtl = sum(ctype(c.c[0]) == "R" for c in tchars) > len(tchars) * 0.2
            tables.append((t.bbox, table_html(t, tchars, rtl)))
            used.update(inside)
        except Exception as e:                         # keep the text: it falls back to the body
            stats["warnings"].append(f"p{page.number + 1}: table skipped: {e}")
    rest = [c for i, c in enumerate(chars) if i not in used]
    return tables, rest


# ---------------------------------------------------------------- 4. columns
def find_gutter(lines: list[list[Ch]], width: float):
    """x of the gap between the two columns, or None for a single-column page."""
    if len(lines) < 6:
        return None
    cover = [0] * (int(width) + 2)
    for line in lines:
        hit = set()
        for c in line:
            hit.update(range(max(0, int(c.x0)), min(len(cover), int(c.x1) + 1)))
        for x in hit:
            cover[x] += 1
    lo, hi = int(width * 0.38), int(width * 0.62)
    m = min(cover[lo:hi])
    if m > 0.12 * len(lines):
        return None
    best, run_start, best_len = None, None, 0         # centre of the widest empty stretch
    for x in range(lo, hi + 1):
        if x < hi and cover[x] <= m:
            run_start = x if run_start is None else run_start
        elif run_start is not None:
            if x - run_start > best_len:
                best_len, best = x - run_start, (run_start + x) / 2
            run_start = None
    return best if best_len >= 4 else None


@dataclass
class Item:
    kind: str        # "line" | "table"
    col: str         # "R" | "L" | "F" (full width)
    y: float
    x0: float = 0
    x1: float = 0
    toks: list = None
    size: float = 0
    bold: float = 0  # share of bold characters
    md: str = ""
    parts: list = None   # pieces of the line separated by a wide blank (side-by-side blocks)
    sig: bool = False    # a side-by-side (signature) block


# ---------------------------------------------------------------- 6b. side-by-side blocks
# Signatures (and similar layouts) put several blocks next to each other:
#
#     وزير الصحة             وزير التعليم العالي
#                             والبحث العلمي
#     عبد الحق سايحي          كمال بداري
#
# Read line by line, the roles and names get mixed up. Instead, each line is cut at
# its wide blanks, the pieces are stacked into vertical "slots" by x position, and
# the block is written as a one-row table: one cell per signer, lines kept with <br>.
def split_parts(chars: list[Ch]) -> list[list[Ch]]:
    """Cut a visual line where there is a blank wider than 2.5 x the font size."""
    cs = sorted(chars, key=lambda c: c.x0)
    size = statistics.median(c.size for c in cs)
    parts, right = [[cs[0]]], cs[0].x1
    for c in cs[1:]:
        if c.x0 - right > 2.5 * size:
            parts.append([])
        parts[-1].append(c)
        right = max(right, c.x1)
    return [p for p in parts if any(not c.c.isspace() for c in p)]


def is_bold(chars: list[Ch]) -> bool:
    return sum(c.bold for c in chars) / max(len(chars), 1) > BOLD


def looks_like_signatures(pieces: list[list[Ch]]) -> bool:
    """Roles and names: no digits (titles of texts always carry a date), no full stop or
    «–––» rule at the end (titles), and pieces of two words or more on average
    (unruled table headers are single words: «اعتماد / الدفع»)."""
    texts = [tokens_text(render_line(p)) for p in pieces]
    if any(re.search(r"\d|[–—_]{3,}|\.$", t) for t in texts):
        return False
    return sum(len(t.split()) for t in texts) / max(len(texts), 1) >= 2


def side_by_side_rows(lines: list[list[Ch]], width: float) -> set[int]:
    """Indexes of lines that belong to a side-by-side block spanning the page: bold lines
    made of short pieces, at least two of them with two pieces or more, plus the bold
    lines sandwiched between them (a role written on two lines: «والبحث العلمي»)."""
    def short_bold_parts(line):
        parts = split_parts(line)
        ok = is_bold(line) and all(max(c.x1 for c in p) - min(c.x0 for c in p) < 0.45 * width
                                   for p in parts) and looks_like_signatures(parts)
        return ok, len(parts)

    info = [short_bold_parts(l) for l in lines]
    multi = [i for i, (ok, n) in enumerate(info) if ok and n >= 2]
    rows = set()
    for a, b in zip(multi, multi[1:]):
        size = max(c.size for c in lines[b])
        between = range(a + 1, b)
        if lines[b][0].y - lines[a][0].y <= 3.5 * size * (len(between) + 1) \
                and all(info[k][0] for k in between):
            rows.update([a, b, *between])
    return rows


def block_html(block: list[Item], rtl: bool) -> str:
    """Side-by-side pieces -> one-row table, one cell per vertical slot."""
    pieces = [p for it in block for p in it.parts]
    slots = []                                   # [x0, x1, [pieces]]
    for p in sorted(pieces, key=lambda p: min(c.x0 for c in p)):
        x0, x1 = min(c.x0 for c in p), max(c.x1 for c in p)
        for s in slots:
            if min(s[1], x1) - max(s[0], x0) > 0:            # overlaps this slot
                s[0], s[1] = min(s[0], x0), max(s[1], x1)
                s[2].append(p)
                break
        else:
            slots.append([x0, x1, [p]])
    slots.sort(key=lambda s: -s[0] if rtl else s[0])
    cells = []
    for _, _, ps in slots:
        ps.sort(key=lambda p: min(c.y for c in p))
        cells.append("<br>".join(html.escape(tokens_text(render_line(p)), quote=False) for p in ps))
    tds = "".join(f"<td>{c}</td>" for c in cells)
    return f'<table dir="{"rtl" if rtl else "ltr"}">\n<tbody>\n<tr>{tds}</tr>\n</tbody>\n</table>'


def group_side_by_side(items: list[Item]) -> list[Item]:
    """Replace consecutive side-by-side lines of the same column with one table item."""
    out, i = [], 0
    while i < len(items):
        it = items[i]
        if it.kind == "line" and it.parts and len(it.parts) >= 2 and it.bold > BOLD:
            block = [it]
            while i + len(block) < len(items):
                nx, last = items[i + len(block)], block[-1]
                if (nx.kind != "line" or nx.col != it.col or nx.bold <= BOLD
                        or nx.y - last.y > 3.5 * nx.size):
                    break
                block.append(nx)
            while len(block[-1].parts) < 2:                   # end on a real two-piece line
                block.pop()
            if sum(len(b.parts) >= 2 for b in block) >= 2 and \
                    looks_like_signatures([p for b in block for p in b.parts]):
                n_ar = sum(ctype(c.c[0]) == "R" for b in block for p in b.parts for c in p)
                n_lat = sum(ctype(c.c[0]) == "L" for b in block for p in b.parts for c in p)
                out.append(Item("table", it.col, it.y, min(b.x0 for b in block), max(b.x1 for b in block),
                                md=block_html(block, n_ar > n_lat), sig=True))
                i += len(block)
                continue
        out.append(it)
        i += 1
    return out


def page_items(page, rtl: bool, stats: dict) -> list[Item]:
    chars = [c for c in page_chars(page) if c.y > HEADER_Y]
    tables, chars = page_tables(page, chars, stats)
    lines = cluster_lines(chars)
    gutter = find_gutter(lines, page.rect.width)
    # a signature block spanning both columns must not be cut in two by the gutter
    keep_whole = side_by_side_rows(lines, page.rect.width) if gutter else set()

    items = []
    for n, line in enumerate(lines):
        segs = [("F", line)]
        if gutter and n not in keep_whole:
            left = [c for c in line if c.cx < gutter]
            right = [c for c in line if c.cx >= gutter]
            straddle = any(c.x0 < gutter - 2 and c.x1 > gutter + 2 for c in line)
            close = left and right and min(c.x0 for c in right) - max(c.x1 for c in left) < 8
            if left and right and not straddle and not close:
                segs = [("R", right), ("L", left)]
            elif not straddle and not close:
                segs = [("R" if right else "L", line)]
        for col, cs in segs:
            toks = render_line(cs)
            if not tokens_text(toks):
                continue
            items.append(Item("line", col, min(c.y for c in cs), min(c.x0 for c in cs), max(c.x1 for c in cs),
                              toks, statistics.median(c.size for c in cs),
                              sum(c.bold for c in cs) / len(cs), parts=split_parts(cs)))
    for bbox, md in tables:
        x0, y0, x1, _ = bbox
        col = "F" if not gutter or (x0 < gutter < x1) else ("R" if x0 >= gutter else "L")
        items.append(Item("table", col, y0, x0, x1, md=md))

    # reading order: between full-width elements, first column then second column
    # (Arabic: right then left, French: left then right)
    first, second = ("R", "L") if rtl else ("L", "R")
    items.sort(key=lambda it: it.y)
    ordered, band = [], {"R": [], "L": []}
    for it in items:
        if it.col == "F":
            ordered += band[first] + band[second]
            band = {"R": [], "L": []}
            ordered.append(it)
        else:
            band[it.col].append(it)
    return group_side_by_side(ordered + band[first] + band[second])


# ---------------------------------------------------------------- 7. paragraphs + markdown
PATTERNS = {
    "ar": {
        "article": re.compile(r"^\**\s*(المادة|المادّة)\s"),
        "title": re.compile(r"^(مرسوم|مراسيم|مرسومان|قانون|أمر|قرار|قرارات|مقرر|مقرّر|رأي|نظام|تعليمة|"
                            r"إعلان|مداولة|اتفاقية|اتفاق|استدراك)"),
        "toc": re.compile(r"^(فهرس|الفهرس)"),
    },
    "fr": {
        "article": re.compile(r"^\**\s*(Art\.|Article)\s"),
        "title": re.compile(r"^(D[ée]crets?|Lois?|Ordonnances?|Arr[êe]t[ée]s?|D[ée]cisions?|Avis|R[èe]glements?|"
                            r"Instructions?|D[ée]lib[ée]rations?|Conventions?|Accords?|Proclamations?|"
                            r"Rectificatifs?|Communiqu[ée])\b"),
        "toc": re.compile(r"^SOMMAIRE"),
    },
}
BULLET = re.compile(r"^\**\s*[–\-•—]")


def join_line_tokens(para: list[Item], lang: str) -> list:
    """Tokens of a paragraph; French words cut at a line end are glued back
    (rému- / nération -> rémunération) when the next line starts in lowercase."""
    toks = []
    for it in para:
        nxt = it.toks
        if toks and lang == "fr":
            end = "".join(c for c, _ in toks[-3:]).rstrip()
            if len(end) >= 2 and end[-1] == "-" and end[-2].isalpha() and nxt and nxt[0][0][:1].islower():
                while toks and toks[-1][0].isspace():
                    toks.pop()
                toks.pop()                                     # the hyphen
                toks.extend(nxt)
                continue
        if toks:
            toks.append((" ", False))
        toks.extend(nxt)
    return toks


def to_markdown(items_by_page, body_size: float, lang: str) -> str:
    rtl = lang == "ar"
    pat = PATTERNS[lang]
    out = []
    for pno, items in items_by_page:
        out.append(f"\n<!-- page: {pno} -->\n")
        if isinstance(items, str):                     # a page that failed: keep its anchor + note
            out.append(items)
            continue
        # column bounds, to spot indented first lines and short last lines
        bounds = {}
        for col in "RLF":
            ls = [it for it in items if it.kind == "line" and it.col == col and abs(it.size - body_size) < 1]
            if ls:
                bounds[col] = (min(it.x0 for it in ls), max(it.x1 for it in ls))
        para, prev = [], None

        # the side of a line where a paragraph starts / ends depends on the direction
        def starts_indented(it, col):
            left, right = bounds.get(col, (it.x0, it.x1))
            return it.x1 < right - 0.9 * it.size if rtl else it.x0 > left + 0.9 * it.size

        def ends_short(it, col, k=3.0):
            left, right = bounds.get(col, (it.x0, it.x1))
            return it.x0 > left + k * it.size if rtl else it.x1 < right - k * it.size

        def flush():
            nonlocal para
            if not para:
                return
            toks = join_line_tokens(para, lang)
            text = tokens_text(toks)
            if re.fullmatch(r"[\s–—_\-*]+", text):        # decorative rule under a title
                para = []
                return
            text = re.sub(r"\s*[–—_]{3,}\s*$", "", text)
            size = statistics.median(it.size for it in para)
            bold = sum(it.bold for it in para) / len(para)
            if size >= body_size + 6:
                out.append(f"## {text}")
            elif size >= body_size + 3:
                out.append(f"### {text}")
            elif bold > BOLD and pat["title"].match(text):
                out.append(f"#### {text}")
            elif bold > BOLD:
                out.append(f"**{text}**")
            else:
                out.append(tokens_markdown(toks))
            para = []

        first_col, second_col = ("R", "L") if rtl else ("L", "R")
        for it in items:
            if it.kind == "table":
                flush()
                out.append(it.md)
                prev = None
                continue
            text = tokens_text(it.toks)
            if prev is None:
                new = True
            elif re.search(r"\.{4,}|…", tokens_text(prev.toks)):   # sommaire: one entry per leader
                new = True
            elif it.col != prev.col:
                # text running from the bottom of the first column to the top of the second
                new = not (prev.col == first_col and it.col == second_col
                           and prev.bold < 0.5 and it.bold < 0.5
                           and not ends_short(prev, prev.col, 1.5)      # previous line was full
                           and not starts_indented(it, it.col)
                           and not pat["article"].match(text) and not BULLET.match(text))
            else:
                gap = it.y - prev.y
                both_bold = it.bold > BOLD and prev.bold > BOLD
                new = (
                    gap > 2.2 * it.size
                    or it.size >= body_size + 3 and gap > 1.6 * it.size   # stacked headings
                    or pat["toc"].match(text) is not None or pat["toc"].match(tokens_text(prev.toks)) is not None
                    or abs(it.size - prev.size) > 0.6
                    or (it.bold > BOLD) != (prev.bold > BOLD)
                    or (not both_bold and (                   # bold title blocks are centred/ragged
                        ends_short(prev, it.col)              # previous line stopped short
                        or starts_indented(it, it.col)        # this line is indented
                        or pat["article"].match(text) is not None
                        or BULLET.match(text) is not None))
                )
            if new:
                flush()
            para.append(it)
            prev = it
        flush()
    md = "\n\n".join(out)
    md = re.sub(r"[.…]{5,}", " … ", md)                        # dot leaders and form blanks
    md = re.sub(r"(\d)\s*[–‐‑−]\s*(\d)", r"\1-\2", md)          # «20–07» -> «20-07» (text numbers)
    if lang == "ar":
        md = md.replace("''", '"')                               # quotes drawn as two apostrophes
        md = re.sub(r"(?<=[؀-ۿ\d)*]) +([،؛.؟])", r"\1", md)   # «الجمهوريّة ،» -> «الجمهوريّة،»
        md = re.sub(rf"\s+([{AR_MARKS}])", r"\1", md)            # isolated shadda form ﹼ -> ' ّ'
        md = re.sub(rf"([{AR_MARKS}])\1+", r"\1", md)            # marks doubled by bold overprint
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip() + "\n"


# ---------------------------------------------------------------- dates / issue metadata
AR_MONTHS = {
    "جانفي": 1, "يناير": 1, "فيفري": 2, "فبراير": 2, "مارس": 3, "أفريل": 4, "أبريل": 4, "ابريل": 4,
    "ماي": 5, "مايو": 5, "جوان": 6, "يونيو": 6, "جويلية": 7, "يوليو": 7, "أوت": 8, "غشت": 8,
    "أغسطس": 8, "سبتمبر": 9, "أكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12,
}
FR_MONTHS = {
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "décembre": 12, "decembre": 12,
}
AR_HIJRI = ["محرم", "صفر", "ربيع الأول", "ربيع الثاني", "ربيع الآخر", "جمادى الأولى", "جمادى الثانية",
            "جمادى الآخرة", "رجب", "شعبان", "رمضان", "شوال", "ذو القعدة", "ذي القعدة", "ذو الحجة", "ذي الحجة"]
AR_DAY = r"(\d{1,2}|أول|أوّل)"
AR_GREG = re.compile(AR_DAY + r"\s*(" + "|".join(AR_MONTHS) + r")\s+(?:سنة\s+)?(\d{4})")
AR_HIJRI_RE = re.compile(AR_DAY + r"\s*(" + "|".join(AR_HIJRI) + r")\s+(?:عام\s+)?(\d{4})")
FR_GREG = re.compile(r"\b(\d{1,2})(?:er)?\s+(" + "|".join(FR_MONTHS) + r")\s+(\d{4})", re.I)
FR_HIJRI_RE = re.compile(r"\b(\d{1,2}|Aouel)\s+((?:[A-Z][\w'âäéèêîïôûü]*\s+){1,3}?)(14\d\d)\b")


def strip_marks(s: str) -> str:
    return re.sub(rf"[{AR_MARKS}ٰ]", "", s)


def gregorian_dates(text: str, lang: str) -> list[str]:
    """All Gregorian dates of a text as ISO strings ('أول' / '1er' = 1st)."""
    out = []
    if lang == "ar":
        for d, m, y in AR_GREG.findall(strip_marks(text)):
            out.append(f"{y}-{AR_MONTHS[m]:02d}-{1 if not d.isdigit() else int(d):02d}")
    else:
        for d, m, y in FR_GREG.findall(text):
            out.append(f"{y}-{FR_MONTHS[m.lower()]:02d}-{int(d):02d}")
    return out


def issue_metadata(doc, lang: str) -> dict:
    """Issue number and dates, from the running header of page 2."""
    page = doc[1] if doc.page_count > 1 else doc[0]
    head = [c for c in page_chars(page) if c.y <= HEADER_Y]
    text = " ".join(tokens_text(render_line(l)) for l in cluster_lines(head))
    meta = {}
    if lang == "ar":
        text = strip_marks(text)
        if m := re.search(r"العدد\s*(\d+)", text):
            meta["issue"] = int(m.group(1))
        if h := AR_HIJRI_RE.search(text):
            meta["date_hijri"] = " ".join(h.groups())
    else:
        if m := re.search(r"N°\s*(\d+)", text):
            meta["issue"] = int(m.group(1))
        if h := FR_HIJRI_RE.search(text):
            meta["date_hijri"] = re.sub(r"\s+", " ", " ".join(h.groups())).strip()
    if g := gregorian_dates(text, lang):
        meta["date"] = g[0]
    return meta


# ---------------------------------------------------------------- main
def detect_lang(path: Path) -> str:
    """'ar' / 'fr' from the folder (data/raw/ar/...) or the file prefix (A2024019 / F2024019)."""
    name, parts = path.name.upper(), [p.lower() for p in path.parts]
    if re.match(r"A\d{7}", name):
        return "ar"
    if re.match(r"F\d{7}", name):
        return "fr"
    if "ar" in parts:
        return "ar"
    if "fr" in parts:
        return "fr"
    raise ValueError(f"cannot tell the language of {path}")


def parse_pdf(path: Path, lang: str | None = None):
    """-> (markdown, stats)."""
    global _DOC_RTL
    path = Path(path)
    lang = lang or detect_lang(path)
    _DOC_RTL = lang == "ar"
    stats = {"lang": lang, "warnings": [], "page_errors": [], "empty_pages": []}
    doc = pymupdf.open(path)
    if doc.needs_pass:
        raise ValueError("encrypted PDF")
    pages, sizes = [], []
    for i, page in enumerate(doc):
        if SKIP_FIRST_PAGE and i == 0:
            continue
        try:
            items = page_items(page, _DOC_RTL, stats)
        except Exception as e:                         # one bad page must not lose the issue
            stats["page_errors"].append(f"p{i + 1}: {type(e).__name__}: {e}")
            pages.append((i + 1, f"<!-- parse error on this page: {type(e).__name__} -->"))
            continue
        text_len = sum(len(tokens_text(it.toks)) for it in items if it.kind == "line") + \
            sum(len(it.md) for it in items if it.kind == "table")
        if text_len < 20:                              # no text layer: probably a scan (OCR later)
            stats["empty_pages"].append(i + 1)
        pages.append((i + 1, items))
        sizes += [round(it.size) for it in items if it.kind == "line"]
    body = statistics.mode(sizes) if sizes else 10
    try:
        meta = issue_metadata(doc, lang)
    except Exception as e:
        meta = {}
        stats["warnings"].append(f"metadata: {e}")
    front = ["---", f"source: {path.name}", f"lang: {lang}", f"pages: {doc.page_count}"]
    front += [f"{k}: {v}" for k, v in meta.items()] + ["---", ""]
    md = "\n".join(front) + to_markdown(pages, body, lang)

    stats.update(meta)
    stats["pages"] = doc.page_count
    stats["chars"] = len(md)
    stats["tables"] = md.count("<thead>")                 # ruled data tables
    stats["signature_blocks"] = md.count("<table") - stats["tables"]
    return md, stats


def convert(pdf: str | Path, out_md: str | Path, overwrite: bool = False) -> dict:
    """Parse one PDF and write its Markdown. Never raises: errors go into the returned
    dict, so a batch run keeps going. Used by the notebook (one call per process)."""
    pdf, out_md = Path(pdf), Path(out_md)
    rec = {"pdf": str(pdf), "md": str(out_md), "status": "ok", "error": ""}
    t = time.time()
    try:
        if out_md.exists() and not overwrite:
            rec["status"] = "skipped"
            return rec
        md, stats = parse_pdf(pdf)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_md.with_suffix(".md.part")
        tmp.write_text(md, encoding="utf-8")
        tmp.replace(out_md)                            # atomic: never a half-written .md
        rec.update(stats)
        if stats["page_errors"]:
            rec["status"] = "partial"
    except Exception as e:
        rec["status"] = "error"
        rec["error"] = f"{type(e).__name__}: {e}"
        rec["trace"] = traceback.format_exc(limit=3)
    finally:
        rec["seconds"] = round(time.time() - t, 2)
    return rec


if __name__ == "__main__":
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "data/raw/ar/2024/A2024019.pdf")
    lang = detect_lang(src)
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("data/md") / lang / src.parent.name / (src.stem + ".md")
    r = convert(src, dst, overwrite=True)
    print(f"{src} -> {dst}  [{r['status']}] {r.get('pages', '?')} pages, {r.get('tables', 0)} tables, "
          f"{r.get('signature_blocks', 0)} signature blocks, {r['seconds']}s {r['error']}")
