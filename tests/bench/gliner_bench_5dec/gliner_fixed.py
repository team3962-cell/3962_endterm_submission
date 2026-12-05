"""General post-filter for GLiNER spans inside Kibo's tagger (bench-side only, 5 Dec 2026).

Wraps the Presidio AnalyzerEngine that front/ner.py uses. Only GLiNER results are changed: the GL_*
entities, and the plain PERSON / LOCATION / ORGANIZATION / NRP results that GLiNERRecognizer also returns
(Presidio adds every requested entity name that is not in the mapping as an extra GLiNER label, and
add_spans requests ENTITY_TYPES). Selected by recognition_metadata recognizer_name == "GLiNERRecognizer"; every other Presidio result (IBAN, card, e-mail...) and every Kibo hole in
ner.add_spans (Kibo's own spans, wallet words, form labels, question spans) is left as it is.
No product code is edited: install() swaps ner.add_spans for a thin wrapper that only records the
tagger's claimed spans, then calls the original add_spans.

Before the rules, each GLiNER span is cut by the same Kibo holes add_spans cuts later (claimed spans,
_vocab_re wallet words, _LABEL_RE, _BILL_TO_RE, question spans); the rules judge the ner._trim'd
piece add_spans would mask ("Approve UniswapV3" -> "UniswapV3", whose slot is after "Approve").

Rules (general; no trigger-phrase lists, no new wallet word lists, nothing tuned per test case):
  function_words  A GLiNER span loses edge tokens that are function words; a span made only of them
                  is dropped. Function word = spaCy POS PRON, DET, ADP, CCONJ, SCONJ, PART or AUX
                  (POS from the same spaCy pass Presidio already runs), or a spaCy stop word that is
                  not tagged PROPN, or one of not, no, never, if, else, unless, then, only, and,
                  or (always). A capitalised word counts only as PRON or DET (or from that list):
                  spaCy tags a sentence-initial "Will" (Will Smith) as AUX.
  wallet_slot     ner._in_wallet_slot() (with its _LEADING_CAPS_RE skip of earlier capitalised
                  words) applied to GLiNER spans too. For lowercase text the same check is repeated
                  after also skipping earlier words of ner's existing wallet vocabulary (_vocab_re),
                  so "on arbitrum one" behaves like "on Arbitrum One". _SLOT_BEFORE_RE is already
                  case-insensitive.
  clarification   No GLiNER span inside the framing Kibo's session writes around a clarification
                  (tagger._CLARIFICATION_LINE_RE: '[clarification N] The assistant asked: "..."
                  The user answered: "..."'). The answer text may still be masked; the question is
                  already a hole (question_spans).
  merge           GLiNER spans of the same type separated only by spaces or hyphens (or
                  overlapping) become one span, so "Priya Raman" gets one <person_i>.
"""
from __future__ import annotations

import re
import threading
from typing import Any, Iterable, Sequence

from access_layer.front import ner
from access_layer.front.tagger import _CLARIFICATION_LINE_RE

GL_ENTITIES = frozenset({"GL_PERSON", "GL_LOCATION", "GL_ORGANIZATION", "GL_NRP"})
_NER_LIKE = GL_ENTITIES | {"PERSON", "LOCATION", "ORGANIZATION", "NRP"}
FUNCTION_POS = frozenset({"PRON", "DET", "ADP", "CCONJ", "SCONJ", "PART", "AUX"})
ALWAYS_FUNCTION = frozenset({"not", "no", "never", "if", "else", "unless", "then", "only", "and", "or"})
ALL_RULES = ("function_words", "wallet_slot", "clarification", "merge")

_CTX = threading.local()
_ORIG_ADD_SPANS = ner.add_spans
_GAP_RE = re.compile(r"[ \t-]*")
_LAST_WORD_RE = re.compile(r"([\w'’.-]+)(\s+)$")


def _add_spans(text: str, claimed: Sequence[tuple[int, int, str, str]], *, question_spans: Sequence[tuple[int, int]] = ()):
    _CTX.claimed = list(claimed)
    _CTX.question_spans = list(question_spans)
    try:
        return _ORIG_ADD_SPANS(text, claimed, question_spans=question_spans)
    finally:
        _CTX.claimed = None
        _CTX.question_spans = None


def _kibo_holes(text: str, claimed: Sequence[tuple[int, int, str, str]], question_spans: Sequence[tuple[int, int]],
                vocab: re.Pattern[str]) -> list[tuple[int, int]]:
    """The holes ner.add_spans cuts out of every Presidio span (same sources, computed the same way).

    Cut here first so the function-word and wallet-slot checks see the span add_spans will see
    ("Approve UniswapV3" -> "UniswapV3": "approve" is a wallet word).
    """
    holes = [(c[0], c[1]) for c in claimed]
    holes += [(m.start(), m.end()) for m in vocab.finditer(text)]
    holes += [(m.start(), m.end()) for m in ner._LABEL_RE.finditer(text)]
    holes += [(m.start(), m.end()) for m in ner._BILL_TO_RE.finditer(text)]
    holes += list(question_spans)
    return holes


def install() -> None:
    """Route the tagger's ner.add_spans calls through the recorder (idempotent)."""
    ner.add_spans = _add_spans


def reset_events() -> None:
    _CTX.events = []


def events() -> list[dict]:
    return list(getattr(_CTX, "events", None) or [])


def _note(**ev: Any) -> None:
    if getattr(_CTX, "events", None) is None:
        _CTX.events = []
    _CTX.events.append(ev)


def is_gliner(r: Any) -> bool:
    if r.entity_type in GL_ENTITIES:
        return True
    meta = getattr(r, "recognition_metadata", None) or {}
    return r.entity_type in _NER_LIKE and meta.get("recognizer_name") == "GLiNERRecognizer"


def is_function_token(tok: Any) -> bool:
    if tok.lower_ in ALWAYS_FUNCTION:
        return True
    if tok.text[:1].isupper():
        # A capitalised word is only a function word as a pronoun or determiner ("He", "The"):
        # spaCy tags a sentence-initial name like "Will" (Will Smith) as AUX.
        return tok.pos_ in ("PRON", "DET")
    if tok.pos_ in FUNCTION_POS:
        return True
    return bool(tok.is_stop) and tok.pos_ != "PROPN"


def _trim_function_words(doc: Any, s: int, e: int) -> tuple[int, int]:
    toks = [t for t in doc if t.idx < e and t.idx + len(t.text) > s and not t.is_space]
    while toks and (toks[0].is_punct or is_function_token(toks[0])):
        toks.pop(0)
    while toks and (toks[-1].is_punct or is_function_token(toks[-1])):
        toks.pop()
    if not toks:
        return s, s
    return max(s, toks[0].idx), min(e, toks[-1].idx + len(toks[-1].text))


def _in_slot(text: str, s: int, e: int, claimed: Sequence[tuple[int, int, str, str]], vocab: re.Pattern[str]) -> bool:
    if ner._in_wallet_slot(text, s, e, claimed):
        return True
    # Same rule, any letter case: also skip earlier words of the existing wallet vocabulary.
    bounds = [m.end() for m in ner._SENTENCE_END_RE.finditer(text)]
    start = max([b for b in bounds if b <= s], default=0)
    end = min([b for b in bounds if b >= e], default=len(text))
    if not any(start <= cs < end and t in ("amount", "currency") for cs, _ce, t, _r in claimed):
        return False
    before = text[start:s]
    while True:
        # The slot may be right before the span or before any of the skipped words: a sentence-initial
        # "Approve UniswapV3" would otherwise lose its slot word, because "Approve" is capitalised.
        if ner._SLOT_BEFORE_RE.search(before) is not None:
            return True
        m = _LAST_WORD_RE.search(before)
        if m is None:
            return False
        w = m.group(1)
        if not (w[:1].isupper() or vocab.fullmatch(w)):
            return False
        before = before[:m.start()]


def _framing(text: str) -> list[tuple[int, int]]:
    out = []
    for m in _CLARIFICATION_LINE_RE.finditer(text):
        out += [(m.start(), m.start("a")), (m.end("a"), m.end())]
    return out


def _merge(text: str, pieces: list[tuple[int, int, str, float]]) -> list[tuple[int, int, str, float]]:
    """Same placeholder type (GL_PERSON and PERSON both -> person), only spaces/hyphens between, or overlapping."""
    out: list[tuple[int, int, str, float]] = []
    by_type: dict[str, list[tuple[int, int, str, float]]] = {}
    for p in pieces:
        by_type.setdefault(ner.ENTITY_TYPES.get(p[2], p[2]), []).append(p)
    for ptype, ps in by_type.items():
        ps.sort(key=lambda p: (p[0], p[1]))
        cur = list(ps[0])
        for s, e, t, sc in ps[1:]:
            if s <= cur[1] or _GAP_RE.fullmatch(text[cur[1]:s]):
                if s >= cur[1]:  # touching or a gap of spaces/hyphens (plain overlaps are not logged)
                    _note(rule="merge", type=ptype, value=text[cur[0]:e], parts=[text[cur[0]:cur[1]], text[s:e]])
                cur[1] = max(cur[1], e)
                cur[3] = max(cur[3], sc)
                if t in GL_ENTITIES:
                    cur[2] = t
            else:
                out.append(tuple(cur))  # type: ignore[arg-type]
                cur = [s, e, t, sc]
        out.append(tuple(cur))  # type: ignore[arg-type]
    return out


def postfilter(text: str, results: Iterable[Any], doc: Any, claimed: Sequence[tuple[int, int, str, str]],
               rules: Iterable[str] = ALL_RULES, question_spans: Sequence[tuple[int, int]] = ()) -> list[Any]:
    from presidio_analyzer import RecognizerResult

    rules = set(rules)
    results = list(results)
    gl = [r for r in results if is_gliner(r)]
    other = [r for r in results if not is_gliner(r)]
    framing = _framing(text) if "clarification" in rules else []
    vocab = ner._vocab_re()
    holes = _kibo_holes(text, claimed, question_spans, vocab)
    pieces: list[tuple[int, int, str, float]] = []
    for r in gl:
        segs = [(r.start, r.end)]
        if framing:
            segs = ner._cut(segs, framing)
            if segs != [(r.start, r.end)]:
                _note(rule="clarification", type=r.entity_type, value=text[r.start:r.end],
                      kept=[text[a:b] for a, b in segs])
        for a, b in ner._cut(segs, holes):
            # Rules judge the trimmed piece; the span passed on keeps its own edges unless a rule
            # moved them (add_spans still grows plain PERSON/ORG results from "Dr." over "Smith").
            s, e = ner._trim(text, a, b)
            if s >= e:
                continue
            if "function_words" in rules and doc is not None:
                ns, ne = _trim_function_words(doc, s, e)
                if (ns, ne) != (s, e):
                    _note(rule="function_words", type=r.entity_type, value=text[s:e], kept=text[ns:ne])
                    s, e = a, b = ns, ne
                if s >= e:
                    continue
            if "wallet_slot" in rules and _in_slot(text, s, e, claimed, vocab):
                _note(rule="wallet_slot", type=r.entity_type, value=text[s:e])
                continue
            pieces.append((a, b, r.entity_type, r.score))
    if "merge" in rules and pieces:
        pieces = _merge(text, pieces)
    return other + [RecognizerResult(entity_type=t, start=s, end=e, score=sc) for s, e, t, sc in pieces]


class FixedEngine:
    """Presidio AnalyzerEngine proxy: same analyze() result, GLiNER spans post-filtered."""

    def __init__(self, engine: Any, rules: Iterable[str] = ALL_RULES) -> None:
        self._engine = engine
        self._rules = tuple(rules)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)

    def analyze(self, text: str, language: str, **kw: Any) -> list[Any]:
        arts = self._engine.nlp_engine.process_text(text, language)  # the spaCy pass Presidio runs anyway
        results = self._engine.analyze(text=text, language=language, nlp_artifacts=arts, **kw)
        claimed = getattr(_CTX, "claimed", None) or []
        qspans = getattr(_CTX, "question_spans", None) or []
        return postfilter(text, results, getattr(arts, "tokens", None), claimed, self._rules, qspans)
