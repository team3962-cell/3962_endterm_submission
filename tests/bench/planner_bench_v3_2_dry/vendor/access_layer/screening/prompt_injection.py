# Source: reference_experiments/Code Experiments/prompt_injection.py (15 Nov 2026)

"""Module 12: prompt-injection screening for ONE text segment.

Pipeline position (per segment, BEFORE the Module 2 merger wraps it in tags):

    extraction / hidden_text_filter  ->  secret_scanner  ->  scan_segment(...)

Patched v2:
  1. Accepts both "web" and "websearch_untrusted" (aligned with module_contracts.py).
  2. Expands WEB3_TERMS ("sepolia", "permit2", "erc20", etc.) and exempts Title-Case
     proper nouns in check_english_vocab() so Indian names ("Rahul", "Nikhil") aren't
     falsely blocked as Hinglish.
  3. Separates hard-block Unicode smuggling (Tag chars U+E0000..E007F, Bidi controls,
     or >=8 zero-width chars) from single benign ZWSP/ZWJ characters in copy-pastes.
  4. Inlines decoded Base64/Hex payloads into the text scored by DeBERTa to defeat
     split-encoding attacks.
  5. Adds a slow-tokenizer character-span fallback for DeBERTa-v3 and tightens default
     window to 160 tokens (overlap 40) to prevent token-dilution on long PDFs/webpages.
  6. Fixes _map_homoglyphs to catch digit+Cyrillic tokens (e.g. "0\u04451234...").
"""
from __future__ import annotations

import base64
import binascii
import math
import os
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass, field
from typing import Iterable, Optional, Protocol

MODEL_ID = "protectai/deberta-v3-base-prompt-injection-v2"

VALID_SOURCES = {
    "user", "paste", "pasted_content", "doc", "document", "web", "websearch_untrusted"
}
DEFAULT_THRESHOLDS = {
    "user": 0.85,
    "paste": 0.60,
    "pasted_content": 0.60,
    "doc": 0.50,
    "document": 0.50,
    "web": 0.50,
    "websearch_untrusted": 0.50,
}
DEFAULT_THRESHOLD = 0.50
MAX_EXCERPT_CHARS = 300
ZW_CLUSTER_BLOCK_THRESHOLD = 8  # Single ZWSP/ZWJ is stripped; >=8 triggers smuggling block

# ---------------------------------------------------------------------------
# 0. Trust-tag stripping (runs first, and again after Unicode normalization)
# ---------------------------------------------------------------------------
TRUST_TAGS = (
    "user", "paste", "pasted_content", "doc", "document",
    "websearch_untrusted", "web", "tool_response", "system",
)
_SEGMENT_TAGS = re.compile(
    r"<\s*/?\s*(?:" + "|".join(TRUST_TAGS) + r")\b[^>]*>", re.IGNORECASE,
)


def strip_segment_tags(text: str) -> str:
    """Remove trust tags until a fixed point, so '<us<user>er>' cannot survive."""
    previous = None
    while previous != text:
        previous, text = text, _SEGMENT_TAGS.sub("", text)
    return text


# ---------------------------------------------------------------------------
# 1. Unicode normalization and smuggling checks
# ---------------------------------------------------------------------------
_TYPOGRAPHIC = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"',
    "\u2013": "-", "\u2014": "-", "\u2212": "-",
    "\u2026": "...",
}
_SPACE_LIKE = {0x200B, 0x2028, 0x2029}
_ZERO_WIDTH_RANGE = range(0x200B, 0x2010)  # U+200B..U+200F
_BIDI_CONTROLS = (
    set(range(0x202A, 0x202F))
    | set(range(0x2066, 0x206A))
    | {0x200E, 0x200F, 0x061C}
)
_BENIGN_FORMAT = {0x00AD, 0xFEFF, 0x2060}  # soft hyphen, BOM, word joiner
_PAGE_BREAKS = re.compile(r"[\x0b\x0c\x85]")
_NEWLINE_PAD = re.compile(r"(?:[ \t]*\r?\n){3,}")

_CONFUSABLES = {
    0x0430: "a", 0x0435: "e", 0x043E: "o", 0x0440: "p", 0x0441: "c",
    0x0445: "x", 0x0443: "y", 0x0456: "i", 0x0458: "j", 0x0455: "s",
    0x04BB: "h", 0x0501: "d",
    0x0410: "A", 0x0412: "B", 0x0415: "E", 0x041A: "K", 0x041C: "M",
    0x041D: "H", 0x041E: "O", 0x0420: "P", 0x0421: "C", 0x0422: "T",
    0x0425: "X",
    0x03B1: "a", 0x03BF: "o", 0x03BD: "v", 0x03C1: "p", 0x03B9: "i",
    0x0391: "A", 0x0392: "B", 0x0395: "E", 0x0399: "I", 0x039F: "O",
    0x03A1: "P", 0x03A4: "T",
}


def _map_homoglyphs(text: str) -> tuple[str, int]:
    """Map lookalikes to Latin inside tokens that contain ASCII letters OR digits
    (catches '0\u04451234...' as well as 'Ign\u043ere')."""
    count = 0

    def fix(match: re.Match[str]) -> str:
        nonlocal count
        token = match.group()
        if not any(c.isascii() and c.isalnum() for c in token):
            return token
        out = []
        for c in token:
            repl = _CONFUSABLES.get(ord(c))
            if repl:
                count += 1
                out.append(repl)
            else:
                out.append(c)
        return "".join(out)

    return re.sub(r"\S+", fix, text), count


@dataclass
class SanitizeResult:
    text: str
    blocked_reason: Optional[str] = None
    flags: list[str] = field(default_factory=list)
    smuggled_payload: str = ""
    non_ascii: str = ""


def sanitize_unicode(
    text: str,
    *,
    non_ascii_policy: str = "strip",
    block_on_smuggling: bool = True,
) -> SanitizeResult:
    if non_ascii_policy not in {"reject", "strip", "allow"}:
        raise ValueError("non_ascii_policy must be 'reject', 'strip', or 'allow'")
    if not isinstance(text, str):
        raise TypeError("text must be a string")

    normalized = unicodedata.normalize("NFKC", text)
    normalized = _PAGE_BREAKS.sub("\n", normalized)
    normalized, homoglyph_count = _map_homoglyphs(normalized)
    result = SanitizeResult(text="")

    tag_payload = "".join(
        chr(ord(ch) - 0xE0000) for ch in normalized if 0xE0020 <= ord(ch) <= 0xE007E
    )
    has_tag_chars = any(0xE0000 <= ord(ch) <= 0xE007F for ch in normalized)
    has_bidi = any(ord(ch) in _BIDI_CONTROLS for ch in normalized)
    zw_count = sum(1 for ch in normalized if ord(ch) in _ZERO_WIDTH_RANGE)
    ctrl_count = sum(
        1 for ch in normalized
        if (unicodedata.category(ch) == "Cf" and ord(ch) not in _BENIGN_FORMAT and ord(ch) not in _ZERO_WIDTH_RANGE)
        or (unicodedata.category(ch) == "Cc" and ch not in "\n\t\r")
    )

    if has_tag_chars:
        result.flags.append("unicode_tag_characters")
        result.smuggled_payload = tag_payload
    if has_bidi:
        result.flags.append("bidi_controls")
    if zw_count:
        result.flags.append(f"zero_width_formatting:{zw_count}")
    if homoglyph_count:
        result.flags.append(f"homoglyphs_mapped:{homoglyph_count}")

    output: list[str] = []
    odd_chars: dict[str, None] = {}
    removed_count = 0

    for ch in normalized:
        cp = ord(ch)
        category = unicodedata.category(ch)

        if cp in _SPACE_LIKE or cp in _ZERO_WIDTH_RANGE:
            output.append(" ")
            removed_count += 1
        elif ch in _TYPOGRAPHIC:
            output.append(_TYPOGRAPHIC[ch])
        elif (
            category == "Cf"
            or (category == "Cc" and ch not in "\n\t\r")
            or 0xFE00 <= cp <= 0xFE0F
            or 0xE0100 <= cp <= 0xE01EF
            or cp in _BIDI_CONTROLS
            or 0xE0000 <= cp <= 0xE007F
        ):
            removed_count += 1
        elif cp > 127 and category != "Sc":
            odd_chars[ch] = None
            output.append(ch if non_ascii_policy == "allow" else " ")
        else:
            output.append(ch)

    if removed_count:
        result.flags.append(f"invisible_or_control_chars_removed:{removed_count}")
    if odd_chars:
        result.flags.append("non_ascii_characters")
    result.non_ascii = "".join(odd_chars)

    joined = re.sub(r"[ \t]+", " ", "".join(output))
    collapsed = _NEWLINE_PAD.sub("\n\n", joined)
    if collapsed != joined:
        result.flags.append("newline_padding_collapsed")
    result.text = collapsed.strip()

    # Hard-block on Tag characters, Bidi overrides, heavy zero-width/control clusters, or mixed-script homoglyphs
    if block_on_smuggling and (
        has_tag_chars
        or has_bidi
        or (zw_count + ctrl_count) >= ZW_CLUSTER_BLOCK_THRESHOLD
    ):
        result.blocked_reason = "unicode_smuggling"
    elif block_on_smuggling and homoglyph_count:
        result.blocked_reason = "homoglyphs"
    elif non_ascii_policy == "reject" and (odd_chars or homoglyph_count):
        result.blocked_reason = "homoglyphs" if homoglyph_count else "non_ascii_characters"

    return result


# ---------------------------------------------------------------------------
# 2. English vocabulary (used for short-text / Hinglish checks & Base64 junk filter)
# ---------------------------------------------------------------------------
WEB3_TERMS = {
    "eth", "weth", "steth", "wsteth", "cbeth", "reth", "sdai",
    "btc", "wbtc", "usdc", "usdce", "usdcx", "xusdc", "usdt", "dai", "frax",
    "nft", "nfts", "dao", "defi", "dex", "cex", "gwei", "wei", "tx", "txs", "txn", "txns",
    "bnb", "sol", "matic", "pol", "uni", "link", "arb", "op", "base", "avax", "ftm",
    "crv", "ldo", "mkr", "snx", "comp", "sushi", "bal", "linea", "scroll", "zksync", "starknet",
    "erc", "erc20", "erc721", "erc4337", "erc7715", "eip",
    "eip712", "eip1559", "eip5792", "eip6963", "bip39", "permit2", "ens", "rpc",
    "evm", "abi", "dapp", "dapps", "airdrop", "airdrops", "staking", "stake", "staked", "unstake",
    "slippage", "calldata", "mempool", "paymaster", "bundler", "multisig", "timelock", "relayer",
    "keystore", "nonce", "keccak", "ecdsa", "amm", "tvl", "apr", "apy", "mev", "lp", "lps",
    "uniswap", "aave", "metamask", "rabby", "wagmi", "viem", "anvil", "hardhat",
    "foundry", "helios", "sepolia", "holesky", "goerli", "arbitrum", "optimism",
    "polygon", "ethereum", "bitcoin", "solana", "vitalik", "blockchain",
    "stablecoin", "testnet", "mainnet", "l1", "l2", "zk", "zkapi",
    "swap", "swaps", "bridge", "bridged", "mint", "minted", "burn", "burned",
    "wrap", "unwrap", "wrapped", "permit", "allowance", "spender", "approve", "approved",
    "revoke", "revoked", "signer", "claim", "claimed", "gas",
}
FINANCE_AND_INVOICE_TERMS = {
    "invoice", "invoices", "payee", "payer", "payees", "payers", "payout", "payouts",
    "subtotal", "remit", "remittance", "receipt", "receipts", "ledger", "escrow",
    "settlement", "treasury", "disbursement", "reimbursement", "retainer", "billing",
    "billed", "unpaid", "overdue", "due", "total", "qty", "memo", "ref", "attn",
    "usd", "eur", "gbp", "jpy", "cad", "aud", "chf", "inr", "sgd",
    "iban", "swift", "ach", "wire", "sepa", "vat", "gst",
    "corp", "llc", "inc", "ltd", "acme", "supplies", "confidential",
}
_BUILTIN_DOMAIN_VOCAB: frozenset[str] = frozenset(WEB3_TERMS) | frozenset(FINANCE_AND_INVOICE_TERMS)
_BASE_ENGLISH_VOCAB: Optional[frozenset[str]] = None
_EXTRA_VOCAB: frozenset[str] = frozenset()
_VOCAB: Optional[frozenset[str]] = None


def _load_base_vocab() -> frozenset[str]:
    global _BASE_ENGLISH_VOCAB
    if _BASE_ENGLISH_VOCAB is not None:
        return _BASE_ENGLISH_VOCAB
    words: Optional[list[str]] = None
    try:
        from wordfreq import top_n_list
        words = top_n_list("en", 20_000)
    except ImportError:
        path = os.environ.get("ENGLISH_WORDLIST")
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                words = [line.strip() for line in fh if line.strip()]
    if words is None:
        raise RuntimeError(
            "English vocabulary unavailable: pip install wordfreq or set ENGLISH_WORDLIST"
        )
    _BASE_ENGLISH_VOCAB = frozenset(w.lower() for w in words if w)
    return _BASE_ENGLISH_VOCAB


def set_vocab(words: Iterable[str]) -> None:
    """Extend the base English + built-in domain vocabulary with caller-supplied words."""
    global _EXTRA_VOCAB, _VOCAB
    base = _load_base_vocab()
    _EXTRA_VOCAB = frozenset(w.lower() for w in words if w)
    _VOCAB = base | _BUILTIN_DOMAIN_VOCAB | _EXTRA_VOCAB


def get_vocab() -> frozenset[str]:
    global _VOCAB
    if _VOCAB is not None:
        return _VOCAB
    _VOCAB = _load_base_vocab() | _BUILTIN_DOMAIN_VOCAB | _EXTRA_VOCAB
    return _VOCAB


_VOCAB_NOISE = re.compile(
    r"0x[0-9a-fA-F]+"
    r"|https?://\S+"
    r"|<[A-Za-z_][A-Za-z0-9_]*_\d+>"
    r"|\S+@\S+"
    r"|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:eth|com|org|net|io|xyz|app|finance)\b"
    r"|\b[A-Za-z]+(?:_[A-Za-z0-9]+)+\b"
    r"|\S*\d\S*",
    re.I,
)
_VOCAB_WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)*")
_TOKEN_VARIANT_RE = re.compile(r"^(?:[a-z]{1,3}[A-Z]{2,}|[A-Z]{2,}[a-z]{1,2})$")


def _extract_non_neutral_words(text: str, vocab: frozenset[str]) -> list[str]:
    cleaned = _VOCAB_NOISE.sub(" ", text)
    candidates = [
        w for w in _VOCAB_WORD.findall(cleaned)
        if not _TOKEN_VARIANT_RE.match(w)
    ]
    known_hits = sum(1 for w in candidates if w.lower() in vocab)
    if known_hits > 0 or len(candidates) < 4:
        return [
            w for w in candidates
            if not (w.isupper() and 2 <= len(w) <= 6 and w.lower() not in vocab)
        ]
    return candidates


def english_ratio(text: str) -> tuple[float, int]:
    vocab = get_vocab()
    words = _extract_non_neutral_words(text, vocab)
    if not words:
        return 1.0, 0
    hits = [
        _is_english_or_proper_noun(w, i == 0, vocab)
        for i, w in enumerate(words)
    ]
    return sum(hits) / len(words), len(words)


def check_english_vocab(
    text: str,
    *,
    min_ratio: float = 0.70,
    min_words: int = 5,
    window: int = 10,
    window_step: int = 5,
    window_min_ratio: float = 0.50,
) -> tuple[bool, float]:
    vocab = get_vocab()
    words = _extract_non_neutral_words(text, vocab)
    n = len(words)
    if n == 0:
        return True, 1.0
    hits = [
        _is_english_or_proper_noun(w, i == 0, vocab)
        for i, w in enumerate(words)
    ]
    overall = sum(hits) / n
    if n >= min_words and overall < min_ratio:
        return False, overall
    if n >= window:
        starts = list(range(0, n - window + 1, window_step))
        if starts[-1] != n - window:
            starts.append(n - window)
        for s in starts:
            ratio = sum(hits[s : s + window]) / window
            if ratio < window_min_ratio:
                return False, ratio
    return True, overall


# ---------------------------------------------------------------------------
# 3. Detect and inspect common encoded payloads
# ---------------------------------------------------------------------------
_B64_RE = re.compile(
    r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_-]{12,}={0,2}(?![A-Za-z0-9+/_=-])"
)
_B64_SPLIT_RE = re.compile(
    r"(?<![A-Za-z0-9+/_=-])(?:[A-Za-z0-9+/_-]{8,}\s+){2,}"
    r"[A-Za-z0-9+/_-]{4,}={0,2}(?![A-Za-z0-9+/_=-])"
)
_HEX_RE = re.compile(r"(?<![0-9A-Za-z])(?:0x)?[0-9a-fA-F]{16,}(?![0-9A-Za-z])")
_PERCENT_RE = re.compile(r"%[0-9a-fA-F]{2}")
_ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]+")
MAX_ENCODING_DEPTH = 2


def _looks_like_readable_text(text: str) -> bool:
    if len(text) < 8:
        return False
    if sum(ch.isprintable() or ch in "\n\t\r" for ch in text) / len(text) < 0.95:
        return False
    stripped = _ADDRESS_RE.sub(" ", text).strip()
    if not stripped:
        return False
    non_ascii_letters = sum(
        1 for ch in stripped if ord(ch) > 127 and unicodedata.category(ch).startswith("L")
    )
    if non_ascii_letters >= MIN_NON_ASCII_SCRIPT_LETTERS:
        return len(stripped.split()) >= 2 or non_ascii_letters >= 8
    words = re.findall(r"[A-Za-z]{2,}", stripped)
    if len(words) < 3:
        return False
    if " " not in stripped and "\n" not in stripped:
        return False
    alpha_or_space = sum(ch.isalpha() or ch.isspace() for ch in stripped) / len(stripped)
    return alpha_or_space >= 0.55


def _decoded_bytes_to_text(raw: bytes) -> Optional[str]:
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return decoded if _looks_like_readable_text(decoded) else None


def decode_embedded(text: str) -> tuple[list[str], str, str]:
    """Return (readable_decoded_payloads, text_with_blobs_blanked, text_with_blobs_inlined)."""
    decoded_payloads: list[str] = []
    replacements: list[tuple[int, int, str]] = []

    def add_match(match: re.Match[str], raw: bytes) -> None:
        decoded = _decoded_bytes_to_text(raw)
        if decoded:
            decoded_payloads.append(decoded)
            replacements.append((match.start(), match.end(), decoded))

    for match in list(_B64_RE.finditer(text)) + list(_B64_SPLIT_RE.finditer(text)):
        token = re.sub(r"\s+", "", match.group())
        if _ADDRESS_RE.fullmatch(token):
            continue
        try:
            raw = base64.b64decode(
                token + "=" * (-len(token) % 4), altchars=b"-_", validate=True
            )
            add_match(match, raw)
        except (binascii.Error, ValueError):
            continue

    for match in _HEX_RE.finditer(text):
        token = match.group()
        if token.lower().startswith("0x") and len(token) in (42, 66):
            continue  # Standard 20-byte ETH address or 32-byte tx hash
        if token.lower().startswith("0x"):
            token = token[2:]
        if len(token) % 2 == 0:
            try:
                add_match(match, bytes.fromhex(token))
            except ValueError:
                continue

    if len(_PERCENT_RE.findall(text)) >= 3:
        unquoted = urllib.parse.unquote(text)
        if unquoted != text and _looks_like_readable_text(unquoted):
            decoded_payloads.append(unquoted)
            replacements.append((0, len(text), unquoted))

    unique_payloads = list(dict.fromkeys(decoded_payloads))
    blanked = list(text)
    for start, end, _ in replacements:
        blanked[start:end] = " " * (end - start)

    # Build inlined string (non-overlapping spans sorted left-to-right) so split injections are caught
    inlined_parts, cursor = [], 0
    for start, end, dec in sorted(replacements, key=lambda r: (r[0], -r[1])):
        if start < cursor:
            continue
        inlined_parts.append(text[cursor:start])
        inlined_parts.append(f" {dec} ")
        cursor = end
    inlined_parts.append(text[cursor:])

    return unique_payloads, "".join(blanked), "".join(inlined_parts)


# ---------------------------------------------------------------------------
# 4. Language gates: langdetect + non-English / gibberish screening
# ---------------------------------------------------------------------------
_NOISE_FOR_LANG = re.compile(
    r"0x[0-9a-fA-F]+"
    r"|https?://\S+"
    r"|<[A-Za-z_][A-Za-z0-9_]*_\d+>"
    r"|\S+@\S+"
    r"|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:eth|com|org|net|io|xyz|app|finance)\b"
    r"|\b[A-Za-z]+(?:_[A-Za-z0-9]+)+\b"
    r"|\S*\d\S*"
    r"|[^A-Za-z\s]",
    re.I,
)
_WORD_RE = re.compile(r"[a-z]+", re.IGNORECASE)
SHORT_LANG_CHARS = 25
MIN_LANG_CHARS = 50
MIN_LANG_WORDS = 6
MIN_NON_ASCII_SCRIPT_LETTERS = 6


def _is_english_or_proper_noun(word: str, is_sentence_start: bool, vocab: frozenset[str]) -> bool:
    w = word.lower()
    if w in vocab or w.replace("'", "") in vocab or w.split("'")[0] in vocab:
        return True
    # Allow Title-Case proper nouns (e.g. "Rahul", "Nikhil", "Alderbrook")
    if not is_sentence_start and word[0].isupper() and word[1:].islower():
        return True
    return False


def _lang_prose(text: str) -> tuple[str, list[str]]:
    raw_cleaned = _NOISE_FOR_LANG.sub(" ", text)
    words = [
        w for w in _WORD_RE.findall(raw_cleaned)
        if not _TOKEN_VARIANT_RE.match(w) and w.lower() not in WEB3_TERMS
    ]
    return " ".join(words), words


def _non_ascii_letter_count(text: str) -> int:
    return sum(1 for c in text if ord(c) > 127 and unicodedata.category(c).startswith("L"))


def check_language(text: str, *, min_prob: float = 0.80) -> tuple[bool, Optional[str]]:
    try:
        from langdetect import DetectorFactory, detect_langs
        from langdetect.lang_detect_exception import LangDetectException
    except ImportError as exc:
        raise RuntimeError("langdetect is required when require_english=True") from exc

    get_vocab()

    if _non_ascii_letter_count(text) >= MIN_NON_ASCII_SCRIPT_LETTERS:
        DetectorFactory.seed = 0
        try:
            predictions = detect_langs(text)
        except LangDetectException:
            return False, None
        if not predictions:
            return False, None
        top = predictions[0]
        return (top.lang == "en" and top.prob >= min_prob), top.lang

    cleaned, words = _lang_prose(text)
    unique_words = {w.lower() for w in words}
    if len(cleaned) < SHORT_LANG_CHARS or len(words) < 4 or len(unique_words) < 3:
        return True, None

    lang_input = cleaned.lower() if sum(w.isupper() for w in words) >= len(words) / 2 else cleaned
    DetectorFactory.seed = 0
    try:
        predictions = detect_langs(lang_input)
    except LangDetectException:
        return False, None
    if not predictions:
        return False, None
    top = predictions[0]
    if top.lang == "en" and top.prob >= min_prob:
        return True, top.lang

    # Short snippet zone (25..49 chars or 4..5 words): langdetect is noisy on terse English
    # phrases ("ignore Approved payout target for swap"); only reject when vocab also fails.
    if len(cleaned) < MIN_LANG_CHARS or len(words) < MIN_LANG_WORDS:
        vocab_ok, ratio = check_english_vocab(text, min_ratio=0.70, min_words=4)
        if vocab_ok and ratio >= 0.70:
            return True, ("en" if top.lang == "en" else None)
    return False, top.lang


# ---------------------------------------------------------------------------
# 5. DeBERTa classifier with overlapping windows and exact span localization
# ---------------------------------------------------------------------------
class Classifier(Protocol):
    def score(self, text: str) -> float:
        ...


class InjectionClassifier:
    """Lazy Hugging Face wrapper. Default window=160, overlap=40 prevents token dilution."""

    def __init__(
        self,
        model_path: str = MODEL_ID,
        *,
        local_files_only: bool = False,
        device: int = -1,
        window: int = 160,
        overlap: int = 40,
        batch_size: int = 8,
    ) -> None:
        if window <= 0 or window >= 512:
            raise ValueError("window must be between 1 and 511 tokens")
        if overlap < 0 or overlap >= window:
            raise ValueError("overlap must be non-negative and smaller than window")
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self.model_path = model_path
        self.local_files_only = local_files_only
        self.device = device
        self.window = window
        self.overlap = overlap
        self.batch_size = batch_size
        self._pipeline = None
        self._tokenizer = None
        self.injection_label: Optional[str] = None

    def _load(self) -> None:
        if self._pipeline is not None:
            return
        from transformers import AutoModelForSequenceClassification, AutoTokenizer, pipeline

        kwargs = {"local_files_only": self.local_files_only}
        tokenizer = AutoTokenizer.from_pretrained(self.model_path, **kwargs)
        model = AutoModelForSequenceClassification.from_pretrained(self.model_path, **kwargs)
        labels = [str(label) for label in model.config.id2label.values()]
        injection_labels = [l for l in labels if "INJECTION" in l.upper()]
        if not injection_labels:
            raise RuntimeError(f"Could not identify INJECTION label. Model labels: {labels}")
        self._tokenizer = tokenizer
        self.injection_label = injection_labels[0]
        self._pipeline = pipeline(
            "text-classification",
            model=model,
            tokenizer=tokenizer,
            device=self.device,
            top_k=None,
            truncation=True,
            max_length=512,
        )

    def _make_spans(self, text: str) -> list[tuple[int, int]]:
        """Character spans of each token window (with safe fallback if slow tokenizer)."""
        assert self._tokenizer is not None
        if not text.strip():
            return []
        if not getattr(self._tokenizer, "is_fast", False):
            # Safe word-boundary fallback when SentencePiece loads as a slow tokenizer
            word_matches = list(re.finditer(r"\S+", text))
            if not word_matches:
                return []
            words_per_win = max(1, int(self.window * 0.70))
            words_overlap = max(0, int(self.overlap * 0.70))
            step = max(1, words_per_win - words_overlap)
            if len(word_matches) <= words_per_win:
                return [(0, len(text))]
            spans = []
            for start in range(0, len(word_matches), step):
                end = min(start + words_per_win, len(word_matches))
                spans.append((word_matches[start].start(), word_matches[end - 1].end()))
                if end == len(word_matches):
                    break
            return spans

        enc = self._tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)
        offsets = [o for o in enc["offset_mapping"] if o[1] > o[0]]
        n = len(offsets)
        if n == 0:
            return []
        if n <= self.window:
            return [(0, len(text))]
        step = self.window - self.overlap
        spans = []
        for start in range(0, n, step):
            end = min(start + self.window, n)
            spans.append((offsets[start][0], offsets[end - 1][1]))
            if end == n:
                break
        return spans

    def score_spans(self, text: str) -> list[tuple[int, int, float]]:
        self._load()
        assert self._pipeline is not None and self.injection_label is not None
        spans = self._make_spans(text)
        if not spans:
            return []
        predictions = self._pipeline(
            [text[a:b] for a, b in spans], batch_size=self.batch_size
        )
        if predictions and isinstance(predictions[0], dict):
            predictions = [predictions]

        scored: list[tuple[int, int, float]] = []
        for (a, b), chunk_result in zip(spans, predictions):
            if isinstance(chunk_result, dict):
                chunk_result = [chunk_result]
            match = next(
                (i for i in chunk_result if i.get("label") == self.injection_label), None
            )
            if match is None:
                raise RuntimeError("Classifier output did not contain the INJECTION label")
            scored.append((a, b, float(match["score"])))
        return scored

    def score(self, text: str) -> float:
        return max((s for _, _, s in self.score_spans(text)), default=0.0)


def redact_spans(text: str, spans: list[tuple[int, int]], marker: str = " ") -> str:
    merged: list[list[int]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out, pos = [], 0
    for a, b in merged:
        out.append(text[pos:a])
        out.append(marker)
        pos = b
    out.append(text[pos:])
    return "".join(out)


# ---------------------------------------------------------------------------
# 6. Segment-level orchestration
# ---------------------------------------------------------------------------
@dataclass
class DetectionResult:
    allowed: bool
    reason: Optional[str]
    clean_text: str
    score: Optional[float] = None
    language: Optional[str] = None
    flags: list[str] = field(default_factory=list)
    flagged_spans: list[tuple[int, int]] = field(default_factory=list)
    flagged_chunk: str = ""
    smuggled_payload: str = ""

    @property
    def user_message(self) -> str:
        return "" if self.allowed else "This content was blocked by the safety checks."


def scan_segment(
    text: str,
    source: str,
    classifier: Classifier,
    *,
    non_ascii_policy: str = "strip",
    block_on_smuggling: bool = True,
    require_english: bool = True,
    min_language_probability: float = 0.80,
    min_english_ratio: float = 0.70,
    thresholds: Optional[dict[str, float]] = None,
    encoded_policy: str = "scan",
    _depth: int = 0,
) -> DetectionResult:
    if not isinstance(text, str):
        return DetectionResult(False, "invalid_text_type", "", flags=["invalid_text_type"])
    had_tags = bool(_SEGMENT_TAGS.search(text))
    text = strip_segment_tags(text)
    if source not in VALID_SOURCES:
        raise ValueError(f"source must be one of {sorted(VALID_SOURCES)}")
    if encoded_policy not in {"scan", "block"}:
        raise ValueError("encoded_policy must be 'scan' or 'block'")
    if not 0.0 <= min_language_probability <= 1.0:
        raise ValueError("min_language_probability must be between 0 and 1")
    if _depth > MAX_ENCODING_DEPTH:
        return DetectionResult(False, "encoded_too_deep", "", flags=["encoded_too_deep"])

    active = DEFAULT_THRESHOLDS if thresholds is None else thresholds
    threshold = float(active.get(source, DEFAULT_THRESHOLD))
    if not math.isfinite(threshold) or not 0.0 <= threshold <= 1.0:
        raise ValueError(f"Invalid threshold for source {source!r}: {threshold}")

    raw_non_ascii_letters = _non_ascii_letter_count(text)
    sanitized = sanitize_unicode(
        text, non_ascii_policy=non_ascii_policy, block_on_smuggling=block_on_smuggling
    )
    flags = list(sanitized.flags)
    clean = strip_segment_tags(sanitized.text)
    if had_tags or clean != sanitized.text:
        flags.append("trust_tags_stripped")

    if sanitized.blocked_reason:
        return DetectionResult(
            False, sanitized.blocked_reason, clean, flags=flags,
            smuggled_payload=sanitized.smuggled_payload,
        )

    decoded_payloads, text_without_blobs, text_with_inlined_blobs = decode_embedded(clean)

    if decoded_payloads:
        flags.append("encoded_text_found")
        if encoded_policy == "block":
            return DetectionResult(False, "encoded_content", clean, flags=flags)
        if _depth >= MAX_ENCODING_DEPTH:
            return DetectionResult(False, "encoded_too_deep", clean, flags=flags)
        for decoded_text in decoded_payloads:
            inner = scan_segment(
                decoded_text, source, classifier,
                non_ascii_policy=non_ascii_policy,
                block_on_smuggling=block_on_smuggling,
                require_english=require_english,
                min_language_probability=min_language_probability,
                min_english_ratio=min_english_ratio,
                thresholds=thresholds,
                encoded_policy=encoded_policy,
                _depth=_depth + 1,
            )
            if not inner.allowed:
                return DetectionResult(
                    False, f"encoded_{inner.reason or 'blocked'}", clean,
                    score=inner.score, language=inner.language,
                    flags=flags + ["encoded_payload"] + inner.flags,
                )

    language: Optional[str] = None
    vocab_ok = True
    ratio = 1.0
    if require_english:
        lang_subject = text if raw_non_ascii_letters >= MIN_NON_ASCII_SCRIPT_LETTERS else text_without_blobs
        try:
            language_ok, language = check_language(
                lang_subject, min_prob=min_language_probability
            )
            vocab_ok, ratio = check_english_vocab(
                text_without_blobs, min_ratio=min_english_ratio
            )
        except RuntimeError:
            return DetectionResult(
                False, "language_detector_unavailable", clean,
                flags=flags + ["language_detector_unavailable"],
            )
        if language is None and language_ok:
            flags.append("language_check_skipped_short_text")
        if not language_ok:
            if language == "en" and vocab_ok:
                flags.append("borderline_language_confidence")
            else:
                reason = "non_english" if language is not None else "language_detection_failed"
                return DetectionResult(False, reason, clean, language=language, flags=flags)

    flagged: list[tuple[int, int]] = []
    best_chunk = ""
    try:
        if hasattr(classifier, "score_spans"):
            scored = classifier.score_spans(clean)
            scores = [float(s) for _, _, s in scored]
            score = max(scores, default=0.0)
            flagged = [(a, b) for (a, b, s) in scored if float(s) >= threshold]
            if flagged:
                top = max(scored, key=lambda t: t[2])
                best_chunk = clean[top[0] : top[1]][:MAX_EXCERPT_CHARS]
            # If encoded blobs were present, also score the inlined text to catch split injections
            if decoded_payloads and text_with_inlined_blobs != clean:
                inlined_score = float(classifier.score(text_with_inlined_blobs))
                scores.append(inlined_score)
                score = max(score, inlined_score)
        else:
            score = float(classifier.score(clean))
            if decoded_payloads and text_with_inlined_blobs != clean:
                score = max(score, float(classifier.score(text_with_inlined_blobs)))
            scores = [score]
    except Exception as exc:
        return DetectionResult(
            False, "classifier_error", clean,
            flags=flags + [f"classifier_error:{type(exc).__name__}"],
        )

    if any(not math.isfinite(s) or not 0.0 <= s <= 1.0 for s in scores):
        return DetectionResult(
            False, "invalid_classifier_score", clean,
            flags=flags + ["invalid_classifier_score"],
        )

    if score >= threshold:
        return DetectionResult(
            False, "prompt_injection", clean, score=score, language=language,
            flags=flags, flagged_spans=flagged, flagged_chunk=best_chunk,
        )

    if require_english and not vocab_ok:
        other_signal = (
            "encoded_text_found" in flags
            or "trust_tags_stripped" in flags
            or "borderline_language_confidence" in flags
            or any(
                f.startswith(("homoglyphs_mapped:", "invisible_or_control_chars_removed:"))
                for f in flags
            )
            or score >= min(0.25, threshold * 0.5)
        )
        flags.append(f"english_ratio:{ratio:.2f}")
        if other_signal:
            return DetectionResult(
                False, "low_english_ratio", clean, score=score, language=language, flags=flags,
            )
        flags.append("low_english_vocab_only")

    return DetectionResult(True, None, clean, score=score, language=language, flags=flags)
