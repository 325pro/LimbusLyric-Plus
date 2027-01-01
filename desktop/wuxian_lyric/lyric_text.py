"""Font and single-line text guards shared by the lyric overlays and font picker."""
from PySide6.QtGui import QFontDatabase


_NON_SCALABLE_FONT_FAMILIES = frozenset({
    "fixedsys", "system", "terminal", "small fonts", "ms sans serif", "ms serif",
    "courier", "modern", "roman", "script", "wst_czec", "wst_engl", "wst_fren",
    "wst_germ", "wst_ital", "wst_span", "wst_swed",
})


def _is_non_scalable_font_family(family: str) -> bool:
    name = family.strip()
    if not name:
        return False
    if name.casefold() in _NON_SCALABLE_FONT_FAMILIES:
        return True
    # An unknown family has no styles. Let Qt resolve it through normal fallback.
    return bool(QFontDatabase.styles(name)) and not QFontDatabase.isSmoothlyScalable(name)


# Preserve one code point per input character for the teleprompter word clock.
_LINE_SPACES = str.maketrans(dict.fromkeys("\t\r\n\v\f\u2028\u2029", " "))


def single_line_text(text: str) -> str:
    return text.translate(_LINE_SPACES)


def compact_lyric_text(text: str) -> str:
    return " ".join(text.replace("\u00ad", "").split())
