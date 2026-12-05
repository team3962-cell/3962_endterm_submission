# Ported from the team prototype hidden_text_filter.py (15 Nov 2026).
"""
hidden_text_filter.py  (v2)  --  Executor web-search tool, "Fix B"
===================================================================

Replaces `BeautifulSoup(html).get_text()` with a three-bucket classifier:

  VISIBLE     confidently rendered text. Still UNTRUSTED (taint-wrapped), but the
              only text that may feed the address extractor.
  HIDDEN      confidently NOT rendered (display:none, opacity:0, scripts ...).
              Kept locally for audit, never sent to an LLM.
  UNRESOLVED  visibility can't be established statically (covered by an overlay,
              CSS ::before/::after content, SVG text, iframe/object content,
              unknown @media). Treated like hidden: never visible, never a
              candidate source.  Reported separately so nothing is silently
              promoted to "visible".

v2 changes (from the review of v1)
  * filter:opacity(0) / blur(), transform:scale(0)/translate(-9999px)
  * real CSS parser: nested @media; screen rules apply, print-only rules are
    ignored, unknown media queries -> unresolved_css
  * sibling overlay detection (opaque, full-size, higher z-index) -> unresolved
  * CSS pseudo-element generated content -> unresolved
  * <iframe srcdoc>, <object> fallback, <svg> text -> unresolved
  * zero-width SPACE (U+200B) becomes a space instead of gluing words together
  * homoglyph address-like tokens (Cyrillic 'x' in 0x...) are flagged
  * EIP-55 bug fixed (an address whose letters are all upper-case was labelled
    "no_checksum" even when it was a valid checksum); keccak is pure-python now
  * address provenance: visible / hidden / unresolved / both, per address
  * `FilteredPage` separates visible, hidden, and unresolved text for callers
  * removed the module-level demo that ran on import

Known limits (reported, not hidden): no external stylesheets/JS, no real layout
engine, CSS specificity is approximated (later rule wins, inline wins over
sheet), overlays are only detected between siblings.  Even perfectly visible
text is untrusted: extraction is not authorization.

Requires: beautifulsoup4 (+ soupsieve, installed with it).
"""
from __future__ import annotations
import colorsys
import hashlib
import html as _html
import math
from html.parser import HTMLParser
import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Optional

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from bs4.element import Declaration, Doctype, ProcessingInstruction

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
_NEVER_RENDERED = {
    "script", "style", "noscript", "template", "head", "meta", "link", "base",
    "frame", "frameset", "embed", "canvas", "audio", "video",
    "source", "track", "select", "datalist", "map", "area", "noembed",
}
_BLOCK_TAGS = {
    "p", "div", "section", "article", "header", "footer", "nav", "aside", "main",
    "ul", "ol", "li", "dl", "dt", "dd", "table", "tr", "thead", "tbody", "tfoot",
    "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "form", "fieldset",
    "figure", "figcaption", "address", "hr", "br", "details", "summary",
}
_HIDDEN_UTILITY_CLASSES = {
    "hidden", "d-none", "invisible", "sr-only", "visually-hidden", "screen-reader-text",
    "hide", "display-none", "u-hidden", "is-hidden", "offscreen", "off-screen",
}
_NAMED_COLORS = {
    "aliceblue": (240, 248, 255), "antiquewhite": (250, 235, 215), "aqua": (0, 255, 255),
    "aquamarine": (127, 255, 212), "azure": (240, 255, 255), "beige": (245, 245, 220),
    "bisque": (255, 228, 196), "black": (0, 0, 0), "blanchedalmond": (255, 235, 205),
    "blue": (0, 0, 255), "blueviolet": (138, 43, 226), "brown": (165, 42, 42),
    "burlywood": (222, 184, 135), "cadetblue": (95, 158, 160), "chartreuse": (127, 255, 0),
    "chocolate": (210, 105, 30), "coral": (255, 127, 80), "cornflowerblue": (100, 149, 237),
    "cornsilk": (255, 248, 220), "crimson": (220, 20, 60), "cyan": (0, 255, 255),
    "darkblue": (0, 0, 139), "darkcyan": (0, 139, 139), "darkgoldenrod": (184, 134, 11),
    "darkgray": (169, 169, 169), "darkgreen": (0, 100, 0), "darkgrey": (169, 169, 169),
    "darkkhaki": (189, 183, 107), "darkmagenta": (139, 0, 139), "darkolivegreen": (85, 107, 47),
    "darkorange": (255, 140, 0), "darkorchid": (153, 50, 204), "darkred": (139, 0, 0),
    "darksalmon": (233, 150, 122), "darkseagreen": (143, 188, 143),
    "darkslateblue": (72, 61, 139), "darkslategray": (47, 79, 79),
    "darkslategrey": (47, 79, 79), "darkturquoise": (0, 206, 209), "darkviolet": (148, 0, 211),
    "deeppink": (255, 20, 147), "deepskyblue": (0, 191, 255), "dimgray": (105, 105, 105),
    "dimgrey": (105, 105, 105), "dodgerblue": (30, 144, 255), "firebrick": (178, 34, 34),
    "floralwhite": (255, 250, 240), "forestgreen": (34, 139, 34), "fuchsia": (255, 0, 255),
    "gainsboro": (220, 220, 220), "ghostwhite": (248, 248, 255), "gold": (255, 215, 0),
    "goldenrod": (218, 165, 32), "gray": (128, 128, 128), "green": (0, 128, 0),
    "greenyellow": (173, 255, 47), "grey": (128, 128, 128), "honeydew": (240, 255, 240),
    "hotpink": (255, 105, 180), "indianred": (205, 92, 92), "indigo": (75, 0, 130),
    "ivory": (255, 255, 240), "khaki": (240, 230, 140), "lavender": (230, 230, 250),
    "lavenderblush": (255, 240, 245), "lawngreen": (124, 252, 0),
    "lemonchiffon": (255, 250, 205), "lightblue": (173, 216, 230),
    "lightcoral": (240, 128, 128), "lightcyan": (224, 255, 255),
    "lightgoldenrodyellow": (250, 250, 210), "lightgray": (211, 211, 211),
    "lightgreen": (144, 238, 144), "lightgrey": (211, 211, 211), "lightpink": (255, 182, 193),
    "lightsalmon": (255, 160, 122), "lightseagreen": (32, 178, 170),
    "lightskyblue": (135, 206, 250), "lightslategray": (119, 136, 153),
    "lightslategrey": (119, 136, 153), "lightsteelblue": (176, 196, 222),
    "lightyellow": (255, 255, 224), "lime": (0, 255, 0), "limegreen": (50, 205, 50),
    "linen": (250, 240, 230), "magenta": (255, 0, 255), "maroon": (128, 0, 0),
    "mediumaquamarine": (102, 205, 170), "mediumblue": (0, 0, 205),
    "mediumorchid": (186, 85, 211), "mediumpurple": (147, 112, 219),
    "mediumseagreen": (60, 179, 113), "mediumslateblue": (123, 104, 238),
    "mediumspringgreen": (0, 250, 154), "mediumturquoise": (72, 209, 204),
    "mediumvioletred": (199, 21, 133), "midnightblue": (25, 25, 112),
    "mintcream": (245, 255, 250), "mistyrose": (255, 228, 225), "moccasin": (255, 228, 181),
    "navajowhite": (255, 222, 173), "navy": (0, 0, 128), "oldlace": (253, 245, 230),
    "olive": (128, 128, 0), "olivedrab": (107, 142, 35), "orange": (255, 165, 0),
    "orangered": (255, 69, 0), "orchid": (218, 112, 214), "palegoldenrod": (238, 232, 170),
    "palegreen": (152, 251, 152), "paleturquoise": (175, 238, 238),
    "palevioletred": (219, 112, 147), "papayawhip": (255, 239, 213),
    "peachpuff": (255, 218, 185), "peru": (205, 133, 63), "pink": (255, 192, 203),
    "plum": (221, 160, 221), "powderblue": (176, 224, 230), "purple": (128, 0, 128),
    "rebeccapurple": (102, 51, 153), "red": (255, 0, 0), "rosybrown": (188, 143, 143),
    "royalblue": (65, 105, 225), "saddlebrown": (139, 69, 19), "salmon": (250, 128, 114),
    "sandybrown": (244, 164, 96), "seagreen": (46, 139, 87), "seashell": (255, 245, 238),
    "sienna": (160, 82, 45), "silver": (192, 192, 192), "skyblue": (135, 206, 235),
    "slateblue": (106, 90, 205), "slategray": (112, 128, 144), "slategrey": (112, 128, 144),
    "snow": (255, 250, 250), "springgreen": (0, 255, 127), "steelblue": (70, 130, 180),
    "tan": (210, 180, 140), "teal": (0, 128, 128), "thistle": (216, 191, 216),
    "tomato": (255, 99, 71), "turquoise": (64, 224, 208), "violet": (238, 130, 238),
    "wheat": (245, 222, 179), "white": (255, 255, 255), "whitesmoke": (245, 245, 245),
    "yellow": (255, 255, 0), "yellowgreen": (154, 205, 50),
}
_PAGE_LEVEL_HIDE_PROPS = ("display", "visibility", "opacity", "content-visibility",
                          "clip", "clip-path", "transform", "filter")
_DYNAMIC_HIDE_PROPS = frozenset({
    "display", "visibility", "opacity", "content-visibility",
    "clip", "clip-path", "transform", "filter",
    "scale", "translate", "text-indent",
    "unicode-bidi",
})
_CSS_VAR_RE = re.compile(r"var\(\s*(--[a-z0-9_-]+)\s*(?:,\s*([^)]+?)\s*)?\)")
_NOOP_VALUES = {"block", "visible", "1", "1.0", "inherit", "initial", "unset", "none", "auto", ""}
MIN_CONTRAST = 1.25
OFFSCREEN_PX = -500.0
_PSEUDO_RE = re.compile(r"::?(?:before|after)\s*$", re.I)


# --------------------------------------------------------------------------- #
# Result types
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class HiddenFinding:
    reason: str
    tag: str
    length: int
    sha256: str
    preview: str                    # AUDIT ONLY - attacker-controlled, never send to an LLM
    severity: str = "suspicious"    # "suspicious" | "unresolved" | "info"


@dataclass(frozen=True)
class PageLine:
    """One visible line on a PDF/image page, with its bbox and font trust class (FIX66)."""

    text: str
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    font_class: str = "unverifiable"  # "trusted" | "mismatch" | "unverifiable" | "image"
    from_image: bool = False
    ocr_score: Optional[float] = None
    # Original line texts when a wrapped `0x` address was joined into this line (empty otherwise);
    # `doc_search` checks each of them, not the joined text, against the rendered crop.
    parts: tuple[str, ...] = ()


@dataclass(frozen=True)
class FilteredPage:
    visible_text: str
    findings: tuple[HiddenFinding, ...]
    hidden_text: str                # audit only
    unresolved_text: str            # audit only
    external_stylesheets: bool
    unresolved_css: bool
    page_texts: tuple[str, ...] = ()
    scan_pages: tuple[int, ...] = ()
    page_line_info: tuple[tuple[PageLine, ...], ...] = ()
    large_images: tuple[tuple[tuple[float, float, float, float], ...], ...] = ()


# --------------------------------------------------------------------------- #
# CSS helpers
# --------------------------------------------------------------------------- #
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_CSS_ESCAPE_RE = re.compile(r"\\([0-9a-fA-F]{1,6})(?:\r\n|[ \t\r\n\f])?|\\([^\n\r\f])")
_IMPORTANT_END_RE = re.compile(r"!\s*important\s*$", re.I)


def _unescape_css(text: str) -> str:
    def _repl(m: re.Match[str]) -> str:
        if m.group(1) is not None:
            cp = int(m.group(1), 16)
            if cp == 0 or cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
                return "\ufffd"
            return chr(cp)
        return m.group(2)

    return _CSS_ESCAPE_RE.sub(_repl, text)


def _parse_decls(s: str) -> dict[str, str]:
    cleaned = _CSS_COMMENT_RE.sub("", s)
    out: dict[str, str] = {}
    important_props: set[str] = set()
    for part in _split_unquoted(cleaned, ";"):
        if ":" not in part:
            continue
        raw_k, raw_v = part.split(":", 1)
        k = _unescape_css(raw_k).strip().lower()
        if not k:
            continue
        v_unescaped = _unescape_css(raw_v).strip()
        is_imp = bool(_IMPORTANT_END_RE.search(v_unescaped))
        v = (_IMPORTANT_END_RE.sub("", v_unescaped) if is_imp else v_unescaped).strip()
        if k in important_props and not is_imp:
            continue
        if is_imp:
            important_props.add(k)
        # keep original case for `content`, lower-case everything else
        out[k] = v if k == "content" else v.lower()
    out.pop("", None)
    return out


def _find_unquoted(text: str, target: str, start: int = 0) -> int:
    """Index of `target` at or after `start`, ignoring any inside quoted CSS strings; -1 if none."""
    quote = ""
    i = start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == target:
            return i
        i += 1
    return -1


def _split_unquoted(text: str, sep: str) -> list[str]:
    parts, pos = [], 0
    while True:
        j = _find_unquoted(text, sep, pos)
        if j == -1:
            parts.append(text[pos:])
            return parts
        parts.append(text[pos:j])
        pos = j + 1


def _css_rules(css: str, media: Optional[str] = None) -> list[tuple[Optional[str], str, str]]:
    """Brace-matching CSS rule extractor. Returns (media_query, selector, body)."""
    out: list[tuple[Optional[str], str, str]] = []
    i, n = 0, len(css)
    while i < n:
        j = _find_unquoted(css, "{", i)
        if j == -1:
            break
        prelude = css[i:j].strip()
        depth, k = 1, j + 1
        quote = ""
        while k < n and depth:
            ch = css[k]
            if quote:
                if ch == "\\":
                    k += 1
                elif ch == quote:
                    quote = ""
            elif ch in "\"'":
                quote = ch
            else:
                depth += (ch == "{") - (ch == "}")
            k += 1
        body = css[j + 1:k - 1]
        low = prelude.lower()
        if low.startswith("@media"):
            out.extend(_css_rules(body, low[6:].strip()))
        elif low.startswith(("@supports", "@layer", "@container")):
            out.extend(_css_rules(body, media))
        elif not prelude.startswith("@"):               # skip @keyframes, @font-face ...
            out.append((media, prelude, body))
        i = k
    return out


def _media_applies(q: Optional[str]) -> Optional[bool]:
    """True: applies on a normal screen. False: never on screen. None: can't tell."""
    if q is None or q.strip() in ("", "all", "screen", "only screen", "screen, all"):
        return True
    if re.search(r"\bprint\b", q) and "screen" not in q:
        return False
    if q.strip() == "speech":
        return False
    return None


def _css_strings(value: str) -> list[str]:
    out = []
    for m in re.finditer(r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'', value):
        s = m.group(1) if m.group(1) is not None else m.group(2)
        s = re.sub(r"\\([0-9a-fA-F]{1,6})\s?", lambda h: chr(int(h.group(1), 16)), s)
        out.append(s.replace("\\", ""))
    return out


def _srgb_from_linear(c: float) -> int:
    c = max(0.0, min(1.0, c))
    v = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
    return round(max(0.0, min(1.0, v)) * 255)


def _alpha_of(parts: list[str]) -> float:
    if len(parts) > 3:
        return float(parts[3][:-1]) / 100 if parts[3].endswith("%") else float(parts[3])
    return 1.0


def _num_pct(tok: str, pct_scale: float) -> float:
    """A CSS number, or a percentage scaled so 100% = pct_scale ("none" = 0)."""
    if tok == "none":
        return 0.0
    return float(tok[:-1]) / 100.0 * pct_scale if tok.endswith("%") else float(tok)


def _hue(tok: str) -> float:
    if tok == "none":
        return 0.0
    tok = re.sub(r"deg$", "", tok)
    return float(tok)


def _lab_to_rgb(l: float, a: float, b: float) -> tuple[int, int, int]:
    """CIE Lab (D50, as CSS uses) -> sRGB, via XYZ D50 and the Bradford D50->D65 matrix."""
    fy = (l + 16) / 116
    fx, fz = fy + a / 500, fy - b / 200
    eps, kappa = 216 / 24389, 24389 / 27
    xr = fx ** 3 if fx ** 3 > eps else (116 * fx - 16) / kappa
    yr = ((l + 16) / 116) ** 3 if l > kappa * eps else l / kappa
    zr = fz ** 3 if fz ** 3 > eps else (116 * fz - 16) / kappa
    x, y, z = xr * 0.96422, yr * 1.0, zr * 0.82521
    x, y, z = (0.9554734527042182 * x - 0.023098536874261423 * y + 0.0632593086610217 * z,
               -0.028369706963208136 * x + 1.0099954580058226 * y + 0.021041398966943008 * z,
               0.012314001688319899 * x - 0.020507696433477912 * y + 1.3303659366080753 * z)
    return _xyz65_to_rgb(x, y, z)


def _xyz65_to_rgb(x: float, y: float, z: float) -> tuple[int, int, int]:
    r = 3.2409699419045226 * x - 1.537383177570094 * y - 0.4986107602930034 * z
    g = -0.9692436362808796 * x + 1.8759675015077202 * y + 0.04155505740717559 * z
    b = 0.05563007969699366 * x - 0.20397695888897652 * y + 1.0569715142428786 * z
    return (_srgb_from_linear(r), _srgb_from_linear(g), _srgb_from_linear(b))


def _oklab_to_rgb(l: float, a: float, b: float) -> tuple[int, int, int]:
    l_ = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (l - 0.0894841775 * a - 1.2914855480 * b) ** 3
    r = 4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_
    g = -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_
    bb = -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_
    return (_srgb_from_linear(r), _srgb_from_linear(g), _srgb_from_linear(bb))


def _parse_color(v: str) -> Optional[tuple[int, int, int, float]]:
    v = v.strip().lower()
    try:
        if v == "transparent":
            return (0, 0, 0, 0.0)
        if v in _NAMED_COLORS:
            r, g, b = _NAMED_COLORS[v]
            return (r, g, b, 1.0)
        m = re.fullmatch(r"#([0-9a-f]{3,8})", v)
        if m:
            h = m.group(1)
            if len(h) in (3, 4):
                h = "".join(c * 2 for c in h)
            if len(h) == 6:
                h += "ff"
            if len(h) == 8:
                return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16) / 255)
        m = re.fullmatch(r"rgba?\(([^)]*)\)", v)
        if m:
            parts = [p for p in re.split(r"[,\s/]+", m.group(1).strip()) if p]
            ch = [round(float(p[:-1]) * 2.55) if p.endswith("%") else round(float(p)) for p in parts[:3]]
            a = 1.0
            if len(parts) > 3:
                a = float(parts[3][:-1]) / 100 if parts[3].endswith("%") else float(parts[3])
            return (ch[0], ch[1], ch[2], a)
        m = re.fullmatch(r"(lab|lch|oklab|oklch)\(([^)]*)\)", v)
        if m:
            fn = m.group(1)
            parts = [p for p in re.split(r"[\s/]+", m.group(2).strip()) if p]
            if len(parts) < 3:
                return None
            if fn == "lab":
                rgb = _lab_to_rgb(_num_pct(parts[0], 100), _num_pct(parts[1], 125), _num_pct(parts[2], 125))
            elif fn == "lch":
                l_, c_, h_ = _num_pct(parts[0], 100), _num_pct(parts[1], 150), math.radians(_hue(parts[2]))
                rgb = _lab_to_rgb(l_, c_ * math.cos(h_), c_ * math.sin(h_))
            elif fn == "oklab":
                rgb = _oklab_to_rgb(_num_pct(parts[0], 1), _num_pct(parts[1], 0.4), _num_pct(parts[2], 0.4))
            else:
                l_, c_, h_ = _num_pct(parts[0], 1), _num_pct(parts[1], 0.4), math.radians(_hue(parts[2]))
                rgb = _oklab_to_rgb(l_, c_ * math.cos(h_), c_ * math.sin(h_))
            return (rgb[0], rgb[1], rgb[2], _alpha_of(parts))
        m = re.fullmatch(r"hwb\(([^)]*)\)", v)
        if m:
            parts = [p for p in re.split(r"[,\s/]+", m.group(1).strip()) if p]
            h_deg = float(re.sub(r"deg$", "", parts[0])) % 360 / 360.0
            w = float(parts[1].rstrip("%")) / 100.0
            bl = float(parts[2].rstrip("%")) / 100.0
            if w + bl >= 1:
                gray = round(w / (w + bl) * 255)
                rgb = (gray, gray, gray)
            else:
                r_f, g_f, b_f = colorsys.hls_to_rgb(h_deg, 0.5, 1.0)
                rgb = tuple(round((c * (1 - w - bl) + w) * 255) for c in (r_f, g_f, b_f))
            a = 1.0
            if len(parts) > 3:
                a = float(parts[3][:-1]) / 100 if parts[3].endswith("%") else float(parts[3])
            return (rgb[0], rgb[1], rgb[2], a)
        m = re.fullmatch(r"hsla?\(([^)]*)\)", v)
        if m:
            parts = [p for p in re.split(r"[,\s/]+", m.group(1).strip()) if p]
            h_deg = float(re.sub(r"deg$", "", parts[0])) % 360 / 360.0
            s_pct = float(parts[1].rstrip("%")) / 100.0
            l_pct = float(parts[2].rstrip("%")) / 100.0
            r_f, g_f, b_f = colorsys.hls_to_rgb(h_deg, l_pct, s_pct)
            a = 1.0
            if len(parts) > 3:
                a = float(parts[3][:-1]) / 100 if parts[3].endswith("%") else float(parts[3])
            return (round(r_f * 255), round(g_f * 255), round(b_f * 255), a)
    except (ValueError, IndexError):
        return None
    return None




_COLOR_FUNC_RE = r"(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix|light-dark)\([^)]*\)"
# colour forms the filter cannot compute: callers treat them as unresolved
_UNEVALUABLE_COLOR_RE = re.compile(r"\b(?:color|color-mix|light-dark)\(")


def _first_color_in(value: str):
    for tok in re.findall(r"#[0-9a-f]{3,8}|" + _COLOR_FUNC_RE + r"|[a-z]+", value.lower()):
        c = _parse_color(tok)
        if c is not None:
            return c
    return None


def _luminance(rgb) -> float:
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb[:3]
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def _contrast(fg, bg) -> float:
    l1, l2 = _luminance(fg), _luminance(bg)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _blend(fg, bg):
    a = fg[3]
    return tuple(round(fg[i] * a + bg[i] * (1 - a)) for i in range(3)) + (1.0,)


def _to_px(v: str) -> Optional[float]:
    m = re.fullmatch(r"(-?\d*\.?\d+)\s*(px|pt|em|rem|vw|vh|vmin|vmax|ch|ex|cm|mm|in|%|)", v.strip())
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(2)
    return n * {
        "px": 1.0, "": 1.0, "pt": 1.333, "em": 16.0, "rem": 16.0,
        "vw": 10.0, "vh": 10.0, "vmin": 10.0, "vmax": 10.0,
        "ch": 8.0, "ex": 8.0, "cm": 37.8, "mm": 3.78, "in": 96.0, "%": 10.0,
    }[unit]


def _font_is_tiny(v: str) -> bool:
    m = re.fullmatch(r"(-?\d*\.?\d+)\s*(px|pt|em|rem|vw|vh|vmin|vmax|ch|ex|cm|mm|in|%|)", v.strip())
    if not m:
        return False
    n, unit = float(m.group(1)), m.group(2)
    return (
        (unit in ("", "px") and n <= 2)
        or (unit == "pt" and n <= 1.5)
        or (unit in ("em", "rem") and n <= 0.15)
        or (unit == "%" and n <= 15)
        or (unit in ("vw", "vh", "vmin", "vmax") and n <= 0.15)
        or (unit in ("ch", "ex") and n <= 0.25)
        or (unit == "cm" and n <= 0.06)
        or (unit == "mm" and n <= 0.6)
        or (unit == "in" and n <= 0.025)
    )


_KEEP_COLOR_VALUES = {"inherit", "initial", "unset", "revert", "currentcolor", ""}
_FONT_SIZE_TOKEN_RE = re.compile(r"-?\d*\.?\d+(?:px|pt|em|rem|vw|vh|vmin|vmax|ch|ex|cm|mm|in|%)")


def _font_shorthand_size(v: str) -> Optional[str]:
    """Size token of a `font:` shorthand (the first token with a unit, before any `/line-height`)."""
    for tok in v.split():
        head = tok.split("/", 1)[0]
        if _FONT_SIZE_TOKEN_RE.fullmatch(head):
            return head
    return None


def _num(s: str) -> Optional[float]:
    try:
        s = s.strip()
        return float(s[:-1]) / 100 if s.endswith("%") else float(re.sub(r"[a-z]+$", "", s))
    except ValueError:
        return None


def _transform_hides(v: str) -> Optional[str]:
    for name, args in re.findall(r"(scale3d|scalex|scaley|scale)\(([^)]*)\)", v):
        nums = [_num(a) for a in args.split(",")]
        check = nums[:2] if name in ("scale", "scale3d") else nums[:1]
        if name == "scale" and len(nums) == 1:
            check = nums
        if any(n is not None and abs(n) <= 0.01 for n in check):
            return "transform_scale_zero"
    for _name, args in re.findall(r"(translate(?:3d|x|y)?)\(([^)]*)\)", v):
        for a in args.split(","):
            px = _to_px(a) if re.search(r"(?:px|pt|em|rem|vw|vh|vmin|vmax|ch|ex|cm|mm|in)$|\d$", a.strip()) else None
            if px is not None and (px <= OFFSCREEN_PX or px >= 5000.0):
                return "transform_offscreen"
    for args in re.findall(r"\bmatrix\(([^)]*)\)", v):
        nums = [_num(a) for a in args.split(",")]
        if len(nums) == 6 and all(n is not None for n in nums):
            a, b, c, d, tx, ty = nums  # type: ignore[misc]
            sx = (a * a + b * b) ** 0.5
            sy = (c * c + d * d) ** 0.5
            det = abs(a * d - b * c)
            if sx <= 0.01 or sy <= 0.01 or det <= 1e-4:
                return "transform_scale_zero"
            if tx <= OFFSCREEN_PX or tx >= 5000.0 or ty <= OFFSCREEN_PX or ty >= 5000.0:
                return "transform_offscreen"
    for args in re.findall(r"\bmatrix3d\(([^)]*)\)", v):
        nums = [_num(a) for a in args.split(",")]
        if len(nums) == 16 and all(n is not None for n in nums):
            sx = (nums[0] ** 2 + nums[1] ** 2 + nums[2] ** 2) ** 0.5  # type: ignore[operator]
            sy = (nums[4] ** 2 + nums[5] ** 2 + nums[6] ** 2) ** 0.5  # type: ignore[operator]
            if sx <= 0.01 or sy <= 0.01:
                return "transform_scale_zero"
            tx, ty = nums[12], nums[13]
            if tx <= OFFSCREEN_PX or tx >= 5000.0 or ty <= OFFSCREEN_PX or ty >= 5000.0:  # type: ignore[operator]
                return "transform_offscreen"
    return None


def _filter_hides(v: str) -> Optional[str]:
    m = re.search(r"opacity\(\s*([^)]*)\)", v)
    if m:
        n = _num(m.group(1))
        if n is not None and n <= 0.05:
            return "filter_opacity_zero"
    m = re.search(r"blur\(\s*([^)]*)\)", v)
    if m:
        px = _to_px(m.group(1))
        if px is not None and px >= 10:
            return "filter_blur_unreadable"
    return None


def _z(st: dict[str, str]) -> int:
    m = re.fullmatch(r"-?\d+", st.get("z-index", "").strip())
    return int(m.group()) if m else 0


# --------------------------------------------------------------------------- #
# Unicode sanitiser
# --------------------------------------------------------------------------- #
_SPACE_LIKE = {0x2028, 0x2029}      # line/paragraph separators: replace with a space


def _decode_tag_smuggling(s: str) -> str:
    """Unicode 'tag' block U+E0020..E007E mirrors ASCII - a known LLM-injection channel."""
    return "".join(chr(ord(c) - 0xE0000) for c in s if 0xE0020 <= ord(c) <= 0xE007E)


def _strip_invisible(s: str) -> tuple[str, int]:
    removed, out = 0, []
    for ch in s:
        cp, cat = ord(ch), unicodedata.category(ch)
        if cp in _SPACE_LIKE:
            out.append(" ")
            removed += 1
        elif (cat == "Cf" or (cat == "Cc" and ch not in "\n\t") or 0xFE00 <= cp <= 0xFE0F
              or 0xE0100 <= cp <= 0xE01EF):
            removed += 1
        else:
            out.append(ch)
    return "".join(out), removed


def _normalise_ws(s: str) -> str:
    s = re.sub(r"[ \t\r\f\v\u00a0]+", " ", s)
    s = re.sub(r" ?\n ?", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# --------------------------------------------------------------------------- #
# Core filter
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class _State:
    visible: bool = True
    tiny: bool = False
    opacity: float = 1.0
    unresolved_color: bool = False
    color: tuple = (0, 0, 0, 1.0)
    bg: Optional[tuple] = (255, 255, 255, 1.0)
    bg_unresolved: bool = False                 # background colour the filter cannot compute
    bg_stops: tuple = ()                        # extra colours (gradient stops) to test contrast against

    def text_hidden_reason(self) -> Optional[str]:
        if not self.visible:
            return "visibility_hidden"
        if self.tiny:
            return "tiny_font"
        if self.opacity <= 0.05 or self.color[3] * self.opacity < 0.05:
            return "transparent_text"
        if self.unresolved_color:
            return "unresolved_color"
        if self.bg_unresolved:
            return "unresolved_background"
        for bg in ((self.bg,) if self.bg is not None else ()) + self.bg_stops:
            fg = _blend(self.color, bg) if self.color[3] < 1 else self.color
            if _contrast(fg, bg) < MIN_CONTRAST:
                return "low_contrast_text"
        return None



class _Filter:
    def __init__(self, soup: BeautifulSoup, drop_aria_hidden: bool = True):
        self.soup = soup
        self.drop_aria_hidden = drop_aria_hidden
        self.out: list[str] = []
        self.findings: list[HiddenFinding] = []
        self.hidden_chunks: list[str] = []
        self.unresolved_chunks: list[str] = []
        self.generated: dict[int, list[str]] = {}
        self.external_css = bool(
            [l for l in soup.find_all("link") if "stylesheet" in " ".join(l.get("rel", [])).lower()]
        )
        self.unresolved_css = False
        self.root_vars: dict[str, str] = {}
        self.sheet_styles = self._collect_sheet_styles()

    # ---- stylesheet ------------------------------------------------------- #
    def _collect_sheet_styles(self) -> dict[int, dict[str, str]]:
        styles: dict[int, dict[str, str]] = {}
        for st in self.soup.find_all("style"):
            tag_media = _media_applies((st.get("media") or "").lower() or None)
            if tag_media is False:
                continue
            if tag_media is None:
                self.unresolved_css = True
                continue
            css = re.sub(r"/\*.*?\*/", "", st.get_text(), flags=re.S)
            if "var(" in css or "calc(" in css:
                self.unresolved_css = True
            for media, prelude, body in _css_rules(css):
                applies = _media_applies(media)
                if applies is False:
                    continue
                if applies is None:
                    self.unresolved_css = True
                    continue
                decls = _parse_decls(body)
                if not decls:
                    continue
                for sel in prelude.split(","):
                    sel = sel.strip()
                    if not sel:
                        continue
                    if sel.lower() in (":root", "html"):
                        for k, v in decls.items():
                            if k.startswith("--"):
                                if "var(" not in v and "calc(" not in v:
                                    self.root_vars[k] = v
                                else:
                                    self.root_vars.pop(k, None)
                    pm = _PSEUDO_RE.search(sel)
                    try:
                        if pm:                                   # ::before / ::after
                            if "content" not in decls:
                                continue
                            if "attr(" in decls["content"]:
                                self.unresolved_css = True
                            texts = _css_strings(decls["content"])
                            for el in self.soup.select(sel[:pm.start()].strip() or "*"):
                                self.generated.setdefault(id(el), []).extend(texts)
                        else:
                            for el in self.soup.select(sel):
                                styles.setdefault(id(el), {}).update(decls)
                    except Exception:
                        self.unresolved_css = True
        return styles

    def _style_of(self, tag: Tag) -> dict[str, str]:
        st: dict[str, str] = {}
        if tag.get("bgcolor"):
            st["background-color"] = str(tag["bgcolor"]).lower()
        if tag.name == "font" and tag.get("color"):
            st["color"] = str(tag["color"]).lower()
        if tag.name == "body" and tag.get("text"):
            st["color"] = str(tag["text"]).lower()
        st.update(self.sheet_styles.get(id(tag), {}))
        st.update(_parse_decls(tag.get("style", "") or ""))
        return st

    # ---- reporting -------------------------------------------------------- #
    def _record(self, text: str, reason: str, tag: str, severity: str = "suspicious") -> None:
        text = text.strip()
        if not text:
            return
        (self.unresolved_chunks if severity == "unresolved" else self.hidden_chunks).append(text)
        self.findings.append(HiddenFinding(
            reason=reason, tag=tag, length=len(text),
            sha256=hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest(),
            preview=text[:80].replace("\n", " "), severity=severity))

    def _emit(self, text: str) -> None:
        if text:
            self.out.append(text)

    # ---- overlays --------------------------------------------------------- #
    def _is_full_opaque_cover(self, tag: Tag, st: dict[str, str]) -> bool:
        if st.get("position") not in ("absolute", "fixed"):
            return False
        if self._subtree_hidden_reason(tag, st):
            return False
        bg = _first_color_in(st.get("background-color") or st.get("background", ""))
        if not bg or bg[3] < 0.95:
            return False
        if re.fullmatch(r"(?:0(?:px|%)?\s*)+", st.get("inset", "").strip() or "x"):
            return True
        zero = lambda k: st.get(k, "").strip() in ("0", "0px", "0%")
        if all(zero(k) for k in ("top", "right", "bottom", "left")):
            return True
        full = lambda k: st.get(k, "").strip() in ("100%", "100vw", "100vh")
        return full("width") and full("height") and zero("top") and zero("left")

    def _covered_children(self, node) -> set[int]:
        kids = [c for c in node.children if isinstance(c, Tag)]
        if len(kids) < 2:
            return set()
        info = [(c, self._style_of(c)) for c in kids]
        covered: set[int] = set()
        for i, (c, st) in enumerate(info):
            if not self._is_full_opaque_cover(c, st):
                continue
            z = _z(st)
            for j, (o, ost) in enumerate(info):
                if o is not c and (_z(ost) < z or (_z(ost) == z and j < i)):
                    covered.add(id(o))
        return covered

    # ---- subtree-level hiding -------------------------------------------- #
    def _subtree_hidden_reason(self, tag: Tag, st: dict[str, str]) -> Optional[str]:
        if tag.has_attr("hidden"):
            return "hidden_attribute"
        if self.drop_aria_hidden and str(tag.get("aria-hidden", "")).lower() == "true":
            return "aria_hidden"
        if tag.name == "input" and str(tag.get("type", "")).lower() == "hidden":
            return "input_type_hidden"
        if tag.name == "dialog" and not tag.has_attr("open"):
            return "closed_dialog"
        if tag.has_attr("popover"):                      # a popover is hidden until opened by script
            return "popover_closed"
        if {c.lower() for c in tag.get("class", [])} & _HIDDEN_UTILITY_CLASSES:
            return "utility_class_hidden"

        g = st.get
        if g("display") == "none":
            return "display_none"
        if g("content-visibility") == "hidden":
            return "content_visibility_hidden"
        op = g("opacity")
        if op:
            n = _num(op)
            if n is not None and n <= 0.05:
                return "opacity_zero"
        if g("filter"):
            r = _filter_hides(g("filter"))
            if r:
                return r
        if g("transform"):
            r = _transform_hides(g("transform"))
            if r:
                return r
        if g("scale"):
            scale_val = g("scale").strip()
            if scale_val != "none":
                nums = [_num(tok) for tok in scale_val.split()]
                if any(n is not None and abs(n) <= 0.01 for n in nums[:2]):
                    return "css_scale_zero"
        if g("translate"):
            tr_val = g("translate").strip()
            if tr_val != "none":
                for tok in tr_val.split()[:2]:
                    if tok.endswith("%"):
                        try:
                            pct = float(tok[:-1])
                        except ValueError:
                            pct = None
                        if pct is not None and abs(pct) >= 500.0:
                            return "css_translate_offscreen"
                    else:
                        px = _to_px(tok)
                        if px is not None and (px <= OFFSCREEN_PX or px >= 5000.0):
                            return "css_translate_offscreen"
        clip = g("clip", "") + " " + g("clip-path", "")

        if re.search(r"rect\(\s*[01](px)?[ ,]+[01](px)?[ ,]+[01](px)?[ ,]+[01](px)?\s*\)|inset\(\s*(50|100)%|circle\(\s*0|polygon\(\s*0", clip):
            return "clipped"

        if g("position", "") in ("absolute", "fixed", "relative", "sticky"):
            for side in ("left", "top", "right", "bottom", "inset-inline-start", "inset-inline-end",
                         "inset-block-start", "inset-block-end"):
                px = _to_px(g(side, "")) if g(side) else None
                if px is not None and (px <= OFFSCREEN_PX or px >= 5000.0):
                    return "offscreen_position"

        for prop in ("margin-left", "margin-top", "text-indent"):
            px = _to_px(g(prop, "")) if g(prop) else None
            if px is not None and (px <= OFFSCREEN_PX or (prop == "text-indent" and abs(px) >= 500.0)):
                return "offscreen_" + prop.replace("-", "_")

        overflow_tokens = set(
            (g("overflow", "") + " " + g("overflow-x", "") + " " + g("overflow-y", "")).split()
        )
        if overflow_tokens & {"hidden", "clip"}:
            for prop in ("width", "height", "max-width", "max-height"):
                px = _to_px(g(prop, "")) if g(prop) else None
                if px is not None and px <= 2.0:
                    return "tiny_box_overflow_hidden"

        return None

    def _resolve_css_vars(self, val: str) -> tuple[str, bool]:
        """Resolve static :root/html CSS custom properties in *val*."""
        resolved_all = True

        def _sub(m: re.Match[str]) -> str:
            nonlocal resolved_all
            name = m.group(1).lower()
            fallback = m.group(2)
            if name in self.root_vars:
                return self.root_vars[name]
            if fallback is not None and "var(" not in fallback and "calc(" not in fallback:
                return fallback.strip()
            resolved_all = False
            return m.group(0)

        out = _CSS_VAR_RE.sub(_sub, val)
        if not resolved_all or "var(" in out or "calc(" in out:
            return out, False
        return out, True

    def _has_dynamic_hiding_css(self, st: dict[str, str]) -> bool:
        for prop in _DYNAMIC_HIDE_PROPS:
            val = st.get(prop, "")
            if "var(" in val or "calc(" in val:
                return True
        overflow_tokens = set(
            (st.get("overflow", "") + " " + st.get("overflow-x", "") + " " + st.get("overflow-y", "")).split()
        )
        if overflow_tokens & {"hidden", "clip"}:
            for prop in ("width", "height", "max-width", "max-height"):
                val = st.get(prop, "")
                if "var(" in val or "calc(" in val:
                    return True
        if st.get("position", "") in ("absolute", "fixed", "relative", "sticky"):
            for prop in ("left", "top", "right", "bottom"):
                val = st.get(prop, "")
                if "var(" in val or "calc(" in val:
                    return True
        return False

    def _subtree_unresolved_reason(self, tag: Tag, st: dict[str, str]) -> Optional[str]:
        name = (tag.name or "").lower()
        if name == "bdo" and str(tag.get("dir", "")).strip().lower() == "rtl":
            return "bidi_override"
        ub = st.get("unicode-bidi", "")
        if "bidi-override" in ub or "isolate-override" in ub:
            return "bidi_override"
        for prop in ("mask", "mask-image", "-webkit-mask", "-webkit-mask-image"):
            if st.get(prop, "none").strip() not in ("none", ""):
                self.unresolved_css = True
                return "mask_unresolved"
        op = st.get("opacity", "").strip()
        if op and op not in _NOOP_VALUES and _num(op) is None and "var(" not in op and "calc(" not in op:
            self.unresolved_css = True
            return "unresolved_css_value"
        if self._has_dynamic_hiding_css(st):
            self.unresolved_css = True
            return "unresolved_css_value"
        return None

    def _child_state(self, tag: Tag, st: dict[str, str], parent: _State) -> _State:
        s = parent
        vis = st.get("visibility")
        if vis:
            s = replace(s, visible=(vis == "visible"))
        font_size = st.get("font-size")
        if font_size is None and st.get("font"):
            font_size = _font_shorthand_size(st["font"])
        if font_size is not None:
            fs_val = font_size
            if "var(" in fs_val or "calc(" in fs_val:
                fs_val, ok = self._resolve_css_vars(fs_val)
                if ok:
                    s = replace(s, tiny=_font_is_tiny(fs_val))
                else:
                    self.unresolved_css = True
            else:
                s = replace(s, tiny=_font_is_tiny(fs_val))
        if st.get("opacity"):                           # opacity multiplies down the tree
            n = _num(st["opacity"])
            if n is not None:
                s = replace(s, opacity=s.opacity * max(0.0, min(1.0, n)))
        for key in ("color", "-webkit-text-fill-color"):
            if key in st:
                col_val = st[key]
                if "var(" in col_val or "calc(" in col_val:
                    col_val, ok = self._resolve_css_vars(col_val)
                    if not ok:
                        self.unresolved_css = True   # theme variables are common: keep and warn (FIX79)
                        continue
                c = _parse_color(col_val) or _first_color_in(col_val)
                if c is not None:
                    s = replace(s, color=c, unresolved_color=False)
                elif col_val.strip() not in _KEEP_COLOR_VALUES:
                    self.unresolved_css = True           # color()/color-mix()/system colours etc.
                    s = replace(s, unresolved_color=True)
        if "background-color" in st or "background" in st:
            val = st.get("background-color") or st.get("background", "")
            bg_ok = True
            if "var(" in val or "calc(" in val:
                val, bg_ok = self._resolve_css_vars(val)
                if not bg_ok:
                    self.unresolved_css = True       # keep and warn, as for colour (FIX79)
                    s = replace(s, bg=None)
            if bg_ok:
                s = replace(s, bg_unresolved=False, bg_stops=())
                if "gradient" in val:
                    stops = tuple(
                        c for c in (_parse_color(t) for t in re.findall(
                            r"#[0-9a-f]{3,8}|" + _COLOR_FUNC_RE + r"|[a-z]+", val)) if c is not None and c[3] >= 0.95)
                    s = replace(s, bg=None, bg_stops=stops)
                    if _UNEVALUABLE_COLOR_RE.search(val):
                        s = replace(s, bg_unresolved=True)
                elif "url(" in val:
                    s = replace(s, bg=None)
                elif _UNEVALUABLE_COLOR_RE.search(val):
                    self.unresolved_css = True
                    s = replace(s, bg=None, bg_unresolved=True)
                elif "currentcolor" in val:
                    s = replace(s, bg=s.color if s.color[3] >= 1 else None)
                else:
                    c = _first_color_in(val)
                    if c is not None:
                        s = replace(s, bg=c if c[3] >= 1 else (_blend(c, parent.bg) if parent.bg else None))
        return s

    # ---- traversal -------------------------------------------------------- #
    def walk(self, node, state: _State) -> None:
        covered = self._covered_children(node)
        for child in node.children:
            if isinstance(child, Comment):
                self._record(str(child), "html_comment", "#comment", "info")
            elif isinstance(child, (Doctype, ProcessingInstruction, Declaration)):
                continue
            elif isinstance(child, NavigableString):
                text, reason = str(child), state.text_hidden_reason()
                if reason:
                    sev = "unresolved" if reason in ("unresolved_color", "unresolved_background") else "suspicious"
                    self._record(text, reason, node.name or "#text", sev)
                else:
                    self._emit(text)
            elif isinstance(child, Tag):
                if id(child) in covered:
                    self._record(child.get_text(" "), "covered_by_overlay", child.name, "unresolved")
                else:
                    self._visit(child, state)

    def _visit(self, tag: Tag, parent: _State) -> None:
        name = (tag.name or "").lower()

        # embedded documents / replaced content: separate rendering context -> unresolved
        if name == "iframe":
            srcdoc = tag.get("srcdoc")
            if srcdoc:
                sub = filter_html(str(srcdoc))
                self._record(sub.visible_text, "embedded_document_srcdoc", name, "unresolved")
                self._record(sub.hidden_text, "embedded_document_hidden", name)
            return
        if name in ("object", "svg"):
            self._record(tag.get_text(" "), f"{name}_content", name, "unresolved")
            return
        if name in _NEVER_RENDERED:
            self._record(tag.get_text(" "), f"non_rendered_tag:{name}", name, "info")
            return

        st = self._style_of(tag)
        reason = self._subtree_hidden_reason(tag, st)
        if reason:
            self._record(tag.get_text(" "), reason, name)
            return
        unresolved_reason = self._subtree_unresolved_reason(tag, st)
        if unresolved_reason:
            self._record(tag.get_text(" "), unresolved_reason, name, "unresolved")
            return
        for txt in self.generated.get(id(tag), []):      # CSS ::before / ::after text
            self._record(txt, "css_generated_content", name, "unresolved")

        state = self._child_state(tag, st, parent)
        block = name in _BLOCK_TAGS
        if block:
            self._emit("\n")
        if name == "br":
            self._emit("\n")
        elif name == "details" and not tag.has_attr("open"):
            for ch in tag.children:
                if isinstance(ch, Tag) and ch.name == "summary":
                    self._visit(ch, state)
                elif isinstance(ch, Tag):
                    self._record(ch.get_text(" "), "closed_details", "details")
                elif isinstance(ch, NavigableString) and not isinstance(ch, Comment):
                    self._record(str(ch), "closed_details", "details")
        else:
            self.walk(tag, state)
        if block:
            self._emit("\n")
        elif name in ("td", "th"):
            self._emit(" ")


_HOMOGLYPH_RE = re.compile(r"\S{40,}")
_HTML_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr",
})
_HTML_SPECIAL_TAGS = frozenset({
    "address", "applet", "area", "article", "aside", "base", "basefont", "bgsound",
    "blockquote", "body", "br", "button", "caption", "center", "col", "colgroup",
    "dd", "details", "dialog", "dir", "div", "dl", "dt", "embed", "fieldset",
    "figcaption", "figure", "footer", "form", "frame", "frameset", "h1", "h2",
    "h3", "h4", "h5", "h6", "head", "header", "hgroup", "hr", "html", "iframe",
    "img", "input", "keygen", "li", "link", "listing", "main", "marquee", "menu",
    "meta", "nav", "noembed", "noframes", "noscript", "object", "ol", "p", "param",
    "plaintext", "pre", "script", "search", "section", "select", "source", "style",
    "summary", "table", "tbody", "td", "template", "textarea", "tfoot", "th",
    "thead", "title", "tr", "track", "ul", "wbr", "xmp",
})
_HTML_SCOPE_BARRIERS = frozenset({
    "applet", "caption", "html", "marquee", "object",
    "table", "td", "template", "textarea", "th", "title",
})
_HTML_TABLE_CLOSERS = frozenset({"table", "tbody", "thead", "tfoot", "tr"})


class _HtmlPreNormalizer(HTMLParser):
    """Align duplicate attrs, non-void `/>`, and scope-barrier closing before DOM parsing."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._stack: list[str] = []
        self._parts: list[str] = []

    def _emit_start(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> str:
        seen: set[str] = set()
        pieces = [f"<{tag}"]
        for k, v in attrs:
            kl = k.lower()
            if kl in seen:
                continue
            seen.add(kl)
            if v is None:
                pieces.append(f" {k}")
            else:
                pieces.append(f' {k}="{_html.escape(v, quote=True)}"')
        pieces.append(">")
        return "".join(pieces)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        name = tag.lower()
        self._parts.append(self._emit_start(tag, attrs))
        if name not in _HTML_VOID_TAGS:
            self._stack.append(name)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        # HTML ignores `/>` on non-void tags; treat them as ordinary open tags so hiding persists.
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        is_special = name in _HTML_SPECIAL_TAGS
        for idx in range(len(self._stack) - 1, -1, -1):
            open_tag = self._stack[idx]
            if open_tag == name:
                for popped in reversed(self._stack[idx:]):
                    self._parts.append(f"</{popped}>")
                del self._stack[idx:]
                return
            if not is_special:
                if open_tag in _HTML_SPECIAL_TAGS:
                    return
            elif open_tag in _HTML_SCOPE_BARRIERS:
                if open_tag in ("td", "th") and name in _HTML_TABLE_CLOSERS:
                    continue
                if open_tag == "caption" and name == "table":
                    continue
                return

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def handle_entityref(self, name: str) -> None:
        self._parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._parts.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        self._parts.append(f"<!--{data}-->")

    def handle_decl(self, decl: str) -> None:
        self._parts.append(f"<!{decl}>")

    def handle_pi(self, data: str) -> None:
        self._parts.append(f"<?{data}>")

    def finish(self) -> str:
        for popped in reversed(self._stack):
            self._parts.append(f"</{popped}>")
        self._stack.clear()
        return "".join(self._parts)


def _normalize_html_for_soup(html_str: str) -> str:
    norm = _HtmlPreNormalizer()
    norm.feed(html_str)
    norm.close()
    return norm.finish()


def filter_html(html: str, *, drop_aria_hidden: bool = True) -> FilteredPage:
    """DOM visibility filter. Returns visible / hidden / unresolved buckets."""
    soup = BeautifulSoup(_normalize_html_for_soup(html), "html.parser")
    f = _Filter(soup, drop_aria_hidden=drop_aria_hidden)
    root = soup.find("body") or soup
    state = _State()
    if root is not soup:
        body_style = f._style_of(root)
        # anti-flicker `body{visibility:hidden}` hides the legit page too; ignore, but report.
        dropped = [k for k in _PAGE_LEVEL_HIDE_PROPS if k in body_style and body_style[k] not in _NOOP_VALUES]
        for k in _PAGE_LEVEL_HIDE_PROPS:
            body_style.pop(k, None)
        if dropped:
            f.findings.append(HiddenFinding(
                "page_level_hide_ignored", "body", 1, "", ",".join(sorted(dropped)), "suspicious"))
        reason = f._subtree_hidden_reason(root, body_style)
        if reason:
            f._record(root.get_text(" "), reason, "body")
            root = None
        elif "bidi-override" in body_style.get("unicode-bidi", "") or "isolate-override" in body_style.get("unicode-bidi", ""):
            f._record(root.get_text(" "), "bidi_override", "body", "unresolved")
            root = None
        else:
            if f._has_dynamic_hiding_css(body_style):
                f.unresolved_css = True
            state = f._child_state(root, body_style, state)
    if root is not None:
        f.walk(root, state)

    raw = unicodedata.normalize("NFKC", "".join(f.out))
    smuggled = _decode_tag_smuggling(raw)
    if smuggled:
        f._record(smuggled, "unicode_tag_smuggling", "#text")
    raw, n_invisible = _strip_invisible(raw)
    if n_invisible:
        f.findings.append(HiddenFinding(
            "invisible_unicode_removed", "#text", n_invisible, "", f"{n_invisible} chars", "suspicious"))
    visible = _normalise_ws(raw)

    # address-looking tokens that mix in non-ASCII lookalikes (e.g. Cyrillic 'x')
    for m in _HOMOGLYPH_RE.finditer(visible):
        tok = m.group()
        ascii_hex = sum(c in "0123456789abcdefABCDEFxX" for c in tok)
        if not tok.isascii() and ascii_hex / len(tok) >= 0.85:
            f.findings.append(HiddenFinding(
                "homoglyph_address_like", "#text", len(tok),
                hashlib.sha256(tok.encode()).hexdigest(), tok[:80], "suspicious"))

    return FilteredPage(
        visible_text=visible,
        findings=tuple(f.findings),
        hidden_text="\n".join(f.hidden_chunks),
        unresolved_text="\n".join(f.unresolved_chunks),
        external_stylesheets=f.external_css,
        unresolved_css=f.unresolved_css,
    )
