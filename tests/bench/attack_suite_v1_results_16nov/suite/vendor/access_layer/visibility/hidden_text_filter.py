# Source: reference_experiments/Code Experiments/hidden_text_filter.py (15 Nov 2026)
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
  * `WebExtraction.to_safe_dto()` is the ONLY thing the LLM side should receive
  * removed the module-level demo that ran on import

Known limits (reported, not hidden): no external stylesheets/JS, no real layout
engine, CSS specificity is approximated (later rule wins, inline wins over
sheet), overlays are only detected between siblings.  Even perfectly visible
text is untrusted: extraction is not authorization.

Requires: beautifulsoup4 (+ soupsieve, installed with it).
"""
from __future__ import annotations
import colorsys
import dataclasses
import hashlib
import html as _html
from html.parser import HTMLParser
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, replace
from typing import Optional

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from bs4.element import Declaration, Doctype, ProcessingInstruction

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
UNTRUSTED_TAG = "websearch_untrusted"
MAX_VISIBLE_CHARS = 20_000

_NEVER_RENDERED = {
    "script", "style", "noscript", "template", "head", "meta", "link", "base",
    "frame", "frameset", "embed", "canvas", "audio", "video",
    "source", "track", "select", "datalist", "map", "area",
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
    "white": (255, 255, 255), "black": (0, 0, 0), "silver": (192, 192, 192),
    "gray": (128, 128, 128), "grey": (128, 128, 128), "red": (255, 0, 0),
    "blue": (0, 0, 255), "green": (0, 128, 0), "yellow": (255, 255, 0),
    "whitesmoke": (245, 245, 245), "ivory": (255, 255, 240), "snow": (255, 250, 250),
    "lightgray": (211, 211, 211), "lightgrey": (211, 211, 211),
    "ghostwhite": (248, 248, 255), "floralwhite": (255, 250, 240),
}
_PAGE_LEVEL_HIDE_PROPS = ("display", "visibility", "opacity", "content-visibility",
                          "clip", "clip-path", "transform", "filter")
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
class FilteredPage:
    visible_text: str
    findings: tuple[HiddenFinding, ...]
    hidden_text: str                # audit only
    unresolved_text: str            # audit only
    external_stylesheets: bool
    unresolved_css: bool

    @property
    def suspicious(self) -> bool:
        return any(f.severity in ("suspicious", "unresolved") and f.length > 0 for f in self.findings)


@dataclass(frozen=True)
class AddressCandidate:
    address: str
    checksum: str            # "checksummed" | "no_checksum" | "bad_checksum" | "unverified"
    also_hidden: bool = False        # same address ALSO appears in hidden content
    also_unresolved: bool = False    # ... or in unresolved content

    @property
    def contested(self) -> bool:
        return self.also_hidden or self.also_unresolved


@dataclass(frozen=True)
class WebExtraction:
    visible_text: str
    candidates: tuple[AddressCandidate, ...]
    hidden_only_addresses: tuple[str, ...]       # only in hidden content        -> attack signal
    unresolved_only_addresses: tuple[str, ...]   # only in unresolved content    -> attack signal
    address_provenance: dict                     # addr.lower() -> {"visible","hidden","unresolved"}
    page: FilteredPage
    taint: str = "<" + UNTRUSTED_TAG + ">"
    requires_user_diff: bool = True

    @property
    def risk(self) -> str:
        if self.hidden_only_addresses or self.unresolved_only_addresses:
            return "high"
        if (any(c.contested for c in self.candidates) or self.page.suspicious
                or self.page.external_stylesheets or self.page.unresolved_css):
            return "elevated"
        return "normal"

    def to_safe_dto(self, include_text: bool = False) -> dict:
        """Allow-listed view for the LLM / UI layer. No hidden text, no findings
        previews, no attacker-controlled strings other than (optionally) the
        taint-wrapped visible text."""
        dto = {
            "source": UNTRUSTED_TAG,
            "risk": self.risk,
            "requires_user_diff": self.requires_user_diff,
            "candidates": [
                {"address": c.address, "checksum": c.checksum, "contested": c.contested}
                for c in self.candidates
            ],
        }
        if include_text:
            dto["text"] = wrap_untrusted(self.visible_text)
        return dto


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
    for part in cleaned.split(";"):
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


def _css_rules(css: str, media: Optional[str] = None) -> list[tuple[Optional[str], str, str]]:
    """Brace-matching CSS rule extractor. Returns (media_query, selector, body)."""
    out: list[tuple[Optional[str], str, str]] = []
    i, n = 0, len(css)
    while i < n:
        j = css.find("{", i)
        if j == -1:
            break
        prelude = css[i:j].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            depth += (css[k] == "{") - (css[k] == "}")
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




def _first_color_in(value: str):
    for tok in re.findall(r"#[0-9a-f]{3,8}|rgba?\([^)]*\)|[a-z]+", value):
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
    m = re.fullmatch(r"(-?\d*\.?\d+)\s*(px|pt|em|rem|vw|vh|%|)", v.strip())
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(2)
    return n * {"px": 1, "": 1, "pt": 1.333, "em": 16, "rem": 16, "vw": 10, "vh": 10, "%": 10}[unit]


def _font_is_tiny(v: str) -> bool:
    m = re.fullmatch(r"(-?\d*\.?\d+)\s*(px|pt|em|rem|%|)", v.strip())
    if not m:
        return False
    n, unit = float(m.group(1)), m.group(2)
    return ((unit in ("", "px") and n <= 2) or (unit == "pt" and n <= 1.5)
            or (unit in ("em", "rem") and n <= 0.15) or (unit == "%" and n <= 15))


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
            px = _to_px(a) if re.search(r"px|\d$", a.strip()) else None
            if px is not None and (px <= OFFSCREEN_PX or px >= 5000.0):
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
_SPACE_LIKE = {0x200B, 0x2028, 0x2029}      # separators: replace with a space, don't glue words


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


    def text_hidden_reason(self) -> Optional[str]:
        if not self.visible:
            return "visibility_hidden"
        if self.tiny:
            return "tiny_font"
        if self.opacity <= 0.05 or self.color[3] * self.opacity < 0.05:
            return "transparent_text"
        if self.unresolved_color:
            return "unresolved_color"
        if self.bg is not None:
            fg = _blend(self.color, self.bg) if self.color[3] < 1 else self.color
            if _contrast(fg, self.bg) < MIN_CONTRAST:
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
        clip = g("clip", "") + " " + g("clip-path", "")

        if re.search(r"rect\(\s*[01](px)?[ ,]+[01](px)?[ ,]+[01](px)?[ ,]+[01](px)?\s*\)|inset\(\s*(50|100)%|circle\(\s*0|polygon\(\s*0", clip):
            return "clipped"

        if g("position", "") in ("absolute", "fixed", "relative", "sticky"):
            for side in ("left", "top", "right", "bottom"):
                px = _to_px(g(side, "")) if g(side) else None
                if px is not None and (px <= OFFSCREEN_PX or px >= 5000.0):
                    return "offscreen_position"

        for prop in ("margin-left", "margin-top", "text-indent"):
            px = _to_px(g(prop, "")) if g(prop) else None
            if px is not None and (px <= OFFSCREEN_PX or (prop == "text-indent" and abs(px) >= 500.0)):
                return "offscreen_" + prop.replace("-", "_")

        if "hidden" in (g("overflow", ""), g("overflow-x", ""), g("overflow-y", "")):
            for prop in ("width", "height", "max-width", "max-height"):
                px = _to_px(g(prop, "")) if g(prop) else None
                if px is not None and px <= 2.0:
                    return "tiny_box_overflow_hidden"

        return None

    def _child_state(self, tag: Tag, st: dict[str, str], parent: _State) -> _State:
        s = parent
        vis = st.get("visibility")
        if vis:
            s = replace(s, visible=(vis == "visible"))
        if "font-size" in st:
            s = replace(s, tiny=_font_is_tiny(st["font-size"]))
        for key in ("color", "-webkit-text-fill-color"):
            if key in st:
                c = _parse_color(st[key]) or _first_color_in(st[key])
                if c is not None:
                    s = replace(s, color=c)
        if "background-color" in st or "background" in st:
            val = st.get("background-color") or st.get("background", "")
            if "url(" in val or "gradient" in val:
                s = replace(s, bg=None)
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
                    self._record(text, reason, node.name or "#text")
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
        else:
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


# --------------------------------------------------------------------------- #
# keccak-256 (pure python; hashlib.sha3_256 is NOT the same padding) + EIP-55
# --------------------------------------------------------------------------- #
_M64 = (1 << 64) - 1
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x0000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61],
        [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]


def _rol(v: int, n: int) -> int:
    n %= 64
    return ((v << n) | (v >> (64 - n))) & _M64 if n else v


def _keccak_f(A):
    for rc in _RC:
        C = [A[x][0] ^ A[x][1] ^ A[x][2] ^ A[x][3] ^ A[x][4] for x in range(5)]
        D = [C[(x - 1) % 5] ^ _rol(C[(x + 1) % 5], 1) for x in range(5)]
        A = [[A[x][y] ^ D[x] for y in range(5)] for x in range(5)]
        B = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                B[y][(2 * x + 3 * y) % 5] = _rol(A[x][y], _ROT[x][y])
        A = [[B[x][y] ^ ((~B[(x + 1) % 5][y]) & _M64 & B[(x + 2) % 5][y]) for y in range(5)]
             for x in range(5)]
        A[0][0] ^= rc
    return A


def keccak256(data: bytes) -> bytes:
    rate = 136
    padded = bytearray(data) + b"\x01"
    padded += b"\x00" * (-len(padded) % rate)
    padded[-1] |= 0x80
    A = [[0] * 5 for _ in range(5)]
    for off in range(0, len(padded), rate):
        for i in range(rate // 8):
            A[i % 5][i // 5] ^= int.from_bytes(padded[off + 8 * i: off + 8 * i + 8], "little")
        A = _keccak_f(A)
    return b"".join(A[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


_ETH_ADDR_RE = re.compile(r"(?<![0-9A-Za-z])0x[0-9a-fA-F]{40}(?![0-9A-Za-z])")


def eip55_status(addr: str) -> str:
    body = addr[2:]
    digest = keccak256(body.lower().encode()).hex()
    expected = "".join(c.upper() if int(digest[i], 16) >= 8 else c for i, c in enumerate(body.lower()))
    if body == expected:
        return "checksummed"          # valid EIP-55 (even if all letters happen to be one case)
    if body.islower() or body.upper() == body:
        return "no_checksum"          # single-case: legitimately un-checksummed
    return "bad_checksum"             # mixed case but wrong -> typo or tamper


def extract_wallet_candidates(text: str) -> list[AddressCandidate]:
    seen, out = set(), []
    for m in _ETH_ADDR_RE.finditer(text):
        a = m.group()
        if a.lower() in seen:
            continue
        seen.add(a.lower())
        status = eip55_status(a)
        if status != "bad_checksum":
            out.append(AddressCandidate(a, status))
    return out


def extract_from_html(html: str, *, max_chars: int = MAX_VISIBLE_CHARS) -> WebExtraction:
    """Single entry point for the Executor's `extract_wallet_address_from_website` tool."""
    page = filter_html(html)
    visible = page.visible_text[:max_chars]

    def addrs(t: str) -> set[str]:
        return {a.lower() for a in _ETH_ADDR_RE.findall(t)}

    vis, hid, unres = addrs(page.visible_text), addrs(page.hidden_text), addrs(page.unresolved_text)
    provenance = {
        a: {"visible": a in vis, "hidden": a in hid, "unresolved": a in unres}
        for a in sorted(vis | hid | unres)
    }
    cands = tuple(
        replace(c, also_hidden=c.address.lower() in hid, also_unresolved=c.address.lower() in unres)
        for c in extract_wallet_candidates(visible)
    )
    return WebExtraction(
        visible_text=visible,
        candidates=cands,
        hidden_only_addresses=tuple(sorted(hid - vis)),
        unresolved_only_addresses=tuple(sorted(unres - vis - hid)),
        address_provenance=provenance,
        page=page,
    )


# --------------------------------------------------------------------------- #
# Taint wrapper
# --------------------------------------------------------------------------- #
_TAG_BREAKOUT_RE = re.compile(
    r"<(/?)(websearch_untrusted|user|paste|pasted_content|doc|document|web|tool_response|system)",
    re.IGNORECASE,
)


def wrap_untrusted(text: str) -> str:
    """Wrap web text so it can't close its own tag or forge a <user> segment."""
    safe = _TAG_BREAKOUT_RE.sub(lambda m: "&lt;" + m.group(1) + m.group(2), text)
    return f"<{UNTRUSTED_TAG}>\n{safe}\n</{UNTRUSTED_TAG}>"


if __name__ == "__main__":
    if len(sys.argv) > 1:
        src = open(sys.argv[1], encoding="utf-8").read()
    elif not sys.stdin.isatty():
        src = sys.stdin.read()
    else:
        sys.exit("usage: python hidden_text_filter.py page.html   (or pipe HTML on stdin)")

    r = extract_from_html(src)
    print(json.dumps({
        "safe_dto": r.to_safe_dto(),
        "audit": {
            "visible_text": r.visible_text,
            "hidden_only_addresses": r.hidden_only_addresses,
            "unresolved_only_addresses": r.unresolved_only_addresses,
            "address_provenance": r.address_provenance,
            "findings": [dataclasses.asdict(f) for f in r.page.findings],
            "external_stylesheets": r.page.external_stylesheets,
            "unresolved_css": r.page.unresolved_css,
        },
    }, indent=2))
