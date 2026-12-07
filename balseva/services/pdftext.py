"""Fonts and text drawing for PDFs in English, Hindi and Bangla.

English keeps the built-in Helvetica. Hindi and Bangla use BalSevaDeva / BalSevaBeng (balseva/fonts, built by
scripts/build_fonts.py): Noto Sans Latin merged with Noto Sans Devanagari / Bengali, so a line that mixes a
Hindi label with an English name or a receipt number needs no font switching. The text is shaped with HarfBuzz
(uharfbuzz, through reportlab's shapeStr / ParagraphStyle.shaping) so conjuncts, reph and vowel signs come out
right; without shaping Bangla and Hindi would be drawn letter by letter and be wrong.
"""
from __future__ import annotations

from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from .. import i18n

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"
FAMILIES = {"hi": "BalSevaDeva", "bn": "BalSevaBeng"}
_registered: set[str] = set()


def _register(family: str):
    if family in _registered:
        return
    for style in ("Regular", "Bold"):
        pdfmetrics.registerFont(TTFont(f"{family}-{style}", str(FONT_DIR / f"{family}-{style}.ttf")))
    _registered.add(family)


class PdfText:
    """Fonts for one language plus helpers that shape text when the script needs it."""

    def __init__(self, lang: str | None = None):
        self.lang = lang or i18n.current()
        family = FAMILIES.get(self.lang)
        self.shaped = family is not None
        if family:
            _register(family)
            self.regular, self.bold, self.italic = f"{family}-Regular", f"{family}-Bold", f"{family}-Regular"
        else:
            self.regular, self.bold, self.italic = "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"
        # Hindi/Bangla fonts carry the rupee sign; Helvetica does not, so English PDFs keep "Rs".
        self.rupee = "₹" if self.shaped else "Rs "

    def money(self, value) -> str:
        from ..money import inr
        text = inr(value, symbol=False)
        return ("-" + self.rupee + text[1:]) if text.startswith("-") else self.rupee + text

    def _prep(self, text, font, size):
        text = "" if text is None else str(text)
        if not self.shaped or not text:
            return text, pdfmetrics.stringWidth(text, font, size)
        from reportlab.pdfbase.ttfonts import shapeStr
        s = shapeStr(text, font, size)
        data = getattr(s, "__shapeData__", None)
        width = sum(g.x_advance for g in data) * size / 1000 if data else pdfmetrics.stringWidth(text, font, size)
        return s, width

    def width(self, text, font, size) -> float:
        return self._prep(text, font, size)[1]

    def draw(self, c, x, y, text, font=None, size=10, align="left"):
        font = font or self.regular
        c.setFont(font, size)
        s, w = self._prep(text, font, size)
        if align == "right":
            x -= w
        elif align == "center":
            x -= w / 2
        c.drawString(x, y, s)
        return w

    def fit(self, text, font, size, max_width) -> str:
        """Cut text (with an ellipsis) so it fits max_width points."""
        text = "" if text is None else str(text)
        if self.width(text, font, size) <= max_width:
            return text
        while text and self.width(text + "…", font, size) > max_width:
            text = text[:-1]
        return text + "…"

    def cells(self, data, base_style, size, numeric=(), bold_rows=(), header_color=None):
        """Table data for platypus. English keeps plain strings; Hindi/Bangla cells become shaped Paragraphs
        (a plain string in a Table cell is drawn unshaped)."""
        if not self.shaped:
            return data
        from reportlab.lib.enums import TA_RIGHT
        from reportlab.platypus import Paragraph
        from xml.sax.saxutils import escape
        out = []
        for ri, row in enumerate(data):
            cells = []
            for ci, v in enumerate(row):
                kw = {"fontSize": size, "leading": size * 1.5, "bold": ri in bold_rows}
                if ci in numeric:
                    kw["alignment"] = TA_RIGHT
                if ri == 0 and header_color is not None:
                    kw["textColor"] = header_color
                cells.append(Paragraph(escape("" if v is None else str(v)), self.style(base_style, **kw)))
            out.append(cells)
        return out

    def style(self, base, **kw):
        """A platypus ParagraphStyle in this language's font (shaping on for Hindi/Bangla)."""
        from reportlab.lib.styles import ParagraphStyle
        bold = kw.pop("bold", False) or (base.fontName or "").endswith("Bold")
        st = ParagraphStyle(base.name + "-" + self.lang, parent=base, fontName=self.bold if bold else self.regular, **kw)
        if self.shaped:
            st.shaping = 1
            st.leading = max(st.leading, st.fontSize * 1.45)  # Indic vowel signs need more line height
        return st
