"""Strip non-visible HTML and invisible Unicode so only text a reader sees remains.

Purpose:
    Convert untrusted HTML into normalized visible plain text via
    `access_layer.visibility.html_visible_text` (backed by
    `access_layer.visibility.hidden_text_filter.filter_html`). Retains the legacy
    parser helper strictly for non-HTML content types (`non_html_visible_text`).

Inputs / Outputs:
    - visible_text(html: str) -> str (`_HtmlVisibleText` carrying hidden/unresolved counts)
    - non_html_visible_text(text: str) -> str (for non-HTML responses)

Failure codes:
    - ModuleError("webfetch.visible_text", "bad_html", ...): input is not a string.
"""
from __future__ import annotations
from dataclasses import dataclass
import html as html_lib
from html.parser import HTMLParser
import re
import unicodedata
from typing import Optional

from ..core import ModuleError
from .. import visibility

MODULE = "webfetch.visible_text"

_NEVER_RENDERED = frozenset({"script", "style", "template", "noscript", "head", "meta", "link", "base"})
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr",
})
_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "dd", "details", "dialog", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "summary", "table",
    "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
})
_SPACE_LIKE = frozenset({0x2028, 0x2029})
_OFFSCREEN_NEG_PX = -500.0
_OFFSCREEN_POS_PX = 5000.0
_PX_UNITS = {"px": 1.0, "": 1.0, "pt": 1.333, "em": 16.0, "rem": 16.0, "vw": 10.0, "vh": 10.0, "%": 10.0}
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_CSS_ESCAPE_RE = re.compile(r"\\([0-9a-fA-F]{1,6})(?:\r\n|[ \t\r\n\f])?|\\([^\n\r\f])")
_IMPORTANT_END_RE = re.compile(r"!\s*important\s*$", re.I)
_SPECIAL_TAGS = frozenset({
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
_SCOPE_BARRIERS = frozenset({
    "applet", "caption", "html", "marquee", "object",
    "table", "td", "template", "textarea", "th", "title",
})
_TABLE_SECTION_CLOSERS = frozenset({"table", "tbody", "thead", "tfoot", "tr"})
_LEN_RE = re.compile(r"(-?\d*\.?\d+)\s*(px|pt|em|rem|vw|vh|%|)", re.I)
_CLIP_RE = re.compile(
    r"rect\(\s*0(?:px)?[ ,]+0(?:px)?[ ,]+0(?:px)?[ ,]+0(?:px)?\s*\)"
    r"|inset\(\s*(?:50|100)%"
    r"|circle\(\s*0"
    r"|polygon\(\s*0",
    re.I,
)


def _unescape_css(text: str) -> str:
    def _repl(m: re.Match[str]) -> str:
        if m.group(1) is not None:
            cp = int(m.group(1), 16)
            if cp == 0 or cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
                return "\ufffd"
            return chr(cp)
        return m.group(2)

    return _CSS_ESCAPE_RE.sub(_repl, text)


def _parse_inline_style(style: str) -> dict[str, str]:
    cleaned = _CSS_COMMENT.sub("", style)
    decls: dict[str, str] = {}
    important_props: set[str] = set()
    for part in cleaned.split(";"):
        if ":" not in part:
            continue
        raw_k, raw_v = part.split(":", 1)
        k = _unescape_css(raw_k).strip().lower()
        v_unescaped = _unescape_css(raw_v).strip()
        is_imp = bool(_IMPORTANT_END_RE.search(v_unescaped))
        v = (_IMPORTANT_END_RE.sub("", v_unescaped) if is_imp else v_unescaped).strip().lower()
        if not k:
            continue
        if k in important_props and not is_imp:
            continue
        if is_imp:
            important_props.add(k)
        decls[k] = v
    return decls


def _to_px(val: str) -> Optional[float]:
    m = _LEN_RE.fullmatch(val.strip())
    if not m:
        return None
    return float(m.group(1)) * _PX_UNITS[m.group(2).lower()]


def _parse_unitless_or_pct(val: str) -> Optional[float]:
    s = val.strip()
    try:
        if s.endswith("%"):
            return float(s[:-1].strip()) / 100.0
        return float(re.sub(r"[a-z]+$", "", s, flags=re.I))
    except ValueError:
        return None


def _is_zero_font(val: str) -> bool:
    m = _LEN_RE.fullmatch(val.strip())
    return bool(m and float(m.group(1)) <= 0.0)


def _transform_hides(val: str) -> bool:
    for name, args in re.findall(r"(scale3d|scalex|scaley|scale)\(([^)]*)\)", val, re.I):
        kind = name.lower()
        nums = [_parse_unitless_or_pct(a) for a in args.split(",")]
        check = nums[:2] if kind in ("scale", "scale3d") else nums[:1]
        if kind == "scale" and len(nums) == 1:
            check = nums
        if any(n is not None and abs(n) <= 0.01 for n in check):
            return True
    for args in re.findall(r"translate(?:3d|x|y)?\(([^)]*)\)", val, re.I):
        for a in args.split(","):
            if re.search(r"(?:px|pt|em|rem|vw|vh|%|\d)$", a.strip(), re.I):
                px = _to_px(a)
                if px is not None and (px <= _OFFSCREEN_NEG_PX or px >= _OFFSCREEN_POS_PX):
                    return True
    return False


def _style_hides_subtree(decls: dict[str, str]) -> bool:
    if decls.get("display") == "none":
        return True
    op = decls.get("opacity")
    if op is not None:
        n = _parse_unitless_or_pct(op)
        if n is not None and n <= 0.05:
            return True
    if "font-size" in decls and _is_zero_font(decls["font-size"]):
        return True
    if "transform" in decls and _transform_hides(decls["transform"]):
        return True
    clip = f"{decls.get('clip', '')} {decls.get('clip-path', '')}"
    if _CLIP_RE.search(clip):
        return True
    if decls.get("position") in ("absolute", "fixed", "relative", "sticky"):
        for side in ("left", "top", "right", "bottom"):
            if side in decls:
                px = _to_px(decls[side])
                if px is not None and (px <= _OFFSCREEN_NEG_PX or px >= _OFFSCREEN_POS_PX):
                    return True
    for prop in ("margin-left", "margin-top", "text-indent"):
        if prop in decls:
            px = _to_px(decls[prop])
            if px is not None and (px <= _OFFSCREEN_NEG_PX or (prop == "text-indent" and abs(px) >= 500.0)):
                return True
    if "hidden" in f"{decls.get('overflow', '')} {decls.get('overflow-x', '')} {decls.get('overflow-y', '')}":
        for prop in ("width", "height", "max-width", "max-height"):
            if prop in decls:
                px = _to_px(decls[prop])
                if px is not None and px <= 1.0:
                    return True
    return False


@dataclass(frozen=True)
class _Frame:
    tag: str
    subtree_hidden: bool
    visible: bool


class _VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[_Frame] = [_Frame(tag="#root", subtree_hidden=False, visible=True)]
        self._chunks: list[str] = []

    def _can_emit(self) -> bool:
        top = self._stack[-1]
        return not top.subtree_hidden and top.visible

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        name = tag.lower()
        # HTML keeps the first of duplicate attributes.
        attr_map: dict[str, str] = {}
        for k, v in attrs:
            kl = k.lower()
            if kl not in attr_map:
                attr_map[kl] = "" if v is None else v
        parent = self._stack[-1]

        if name in _VOID_TAGS:
            if self._can_emit() and name in ("br", "hr"):
                self._chunks.append("\n")
            return

        decls = _parse_inline_style(attr_map.get("style", ""))
        hidden = (
            parent.subtree_hidden
            or name in _NEVER_RENDERED
            or "hidden" in attr_map
            or _style_hides_subtree(decls)
        )
        vis = parent.visible
        if "visibility" in decls:
            v = decls["visibility"]
            if v in ("hidden", "collapse"):
                vis = False
            elif v == "visible":
                vis = True

        self._stack.append(_Frame(tag=name, subtree_hidden=hidden, visible=vis))
        if self._can_emit() and name in _BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        # HTML ignores `/>` on non-void elements; handle_starttag already skips pushing void tags.
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        is_special = name in _SPECIAL_TAGS
        for idx in range(len(self._stack) - 1, 0, -1):
            open_tag = self._stack[idx].tag
            if open_tag == name:
                was_emitting = self._can_emit()
                del self._stack[idx:]
                if was_emitting:
                    if name in _BLOCK_TAGS:
                        self._chunks.append("\n")
                    if name in ("td", "th"):
                        self._chunks.append(" ")
                break
            if not is_special:
                if open_tag in _SPECIAL_TAGS:
                    break
            elif open_tag in _SCOPE_BARRIERS:
                if open_tag in ("td", "th") and name in _TABLE_SECTION_CLOSERS:
                    continue
                if open_tag == "caption" and name == "table":
                    continue
                break

    def handle_data(self, data: str) -> None:
        if self._can_emit():
            self._chunks.append(data)

    def text(self) -> str:
        return "".join(self._chunks)


def _strip_invisible_unicode(text: str) -> str:
    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        cat = unicodedata.category(ch)
        if cp in _SPACE_LIKE:
            out.append(" ")
        elif cat == "Cf" or (cat == "Cc" and ch not in "\n\t") or 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
            continue
        else:
            out.append(ch)
    return "".join(out)


class _HtmlVisibleText(str):
    """String subtype carrying HTML visibility filter counts without exposing hidden text."""

    hidden_count: int
    unresolved_count: int
    flags: tuple[str, ...]

    def __new__(
        cls,
        text: str,
        *,
        hidden_count: int = 0,
        unresolved_count: int = 0,
        flags: tuple[str, ...] = (),
    ) -> _HtmlVisibleText:
        obj = super().__new__(cls, text)
        obj.hidden_count = hidden_count
        obj.unresolved_count = unresolved_count
        obj.flags = tuple(flags)
        return obj


def _normalize_ws(text: str) -> str:
    text = re.sub(r"[ \t\r\f\v\u00a0]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def non_html_visible_text(text: str) -> str:
    """Normalize non-HTML text responses (`text/plain`, `application/json`, `application/xml`)."""
    if not isinstance(text, str):
        raise ModuleError(MODULE, "bad_html", f"html must be a string, got {type(text).__name__}")
    parser = _VisibleTextParser()
    parser.feed(text)
    parser.close()
    raw = unicodedata.normalize("NFKC", parser.text())
    return _normalize_ws(_strip_invisible_unicode(raw))


def plain_tag_strip(html: str) -> str:
    """Extract plain text from HTML by stripping tags and script/style elements, keeping hidden text."""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def visible_text(html: str, *, visibility_filter: bool = True) -> str:
    """Return only the text a human reader would see in `html`, filtered via `filter_html`."""
    if not isinstance(html, str):
        raise ModuleError(MODULE, "bad_html", f"html must be a string, got {type(html).__name__}")
    if not visibility_filter:
        return plain_tag_strip(html)
    res = visibility.html_visible_text(html)
    return _HtmlVisibleText(
        res.text,
        hidden_count=res.hidden_count,
        unresolved_count=res.unresolved_count,
        flags=res.flags,
    )
