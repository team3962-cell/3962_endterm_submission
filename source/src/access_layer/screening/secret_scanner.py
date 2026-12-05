# Ported from the team prototype secret_scanner.py (15 Nov 2026).

"""
secret_scanner.py -- Module 3 (Preprocessing) + logging
===============================================================================
Patched v2:
  1. Fixes the false-positive bug where normal 12+ word Web3 prompts containing
     common BIP-39 English words ("check", "wallet", "balance", "before", "you",
     "approve", "any", "token", "transfer") were falsely deleted as seed phrases.
  2. Strips zero-width invisible characters inside hex/base58/seed strings first
     so an attacker or copy-paste quirk (`0x4f3e\u200bdf98...`) cannot split a
     64-hex private key in half to bypass regex detection.
  3. Adds Base64 32-byte high-entropy private key detection.
  4. Loads non-English BIP-39 wordlists gracefully if present on disk without
     crashing if only English is installed.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
MIN_WORDS = 12
MAX_WORDS = 24
MATCH_RATIO = 0.80
MAX_WORD_GAP_CHARS = 16
HEURISTIC_MIN_DISTINCT = 8
HEX64_ENABLED = True
HEX64_MIN_ENTROPY = 3.0
B64_KEY_MIN_ENTROPY = 3.8
VALID_MNEMONIC_LENGTHS = (12, 15, 18, 21, 24)

TAG_RE = re.compile(
    r"</?(?:user|paste|pasted_content|doc|document|web|websearch_untrusted|tool_response)\s*>",
    re.IGNORECASE,
)

# Zero-width characters that could split a 64-hex key or seed word in half
ZERO_WIDTH_STRIP_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00ad]")

# Non-BIP-39 grammar words & Web3 tickers: if a window that FAILS the BIP-39
# checksum contains >= 2 of these, it is English prose, NOT a typo'd seed phrase.
PROSE_STOPWORDS_AND_TICKERS = {
    "the", "and", "for", "with", "not", "are", "was", "were", "have", "has",
    "had", "my", "your", "our", "their", "his", "her", "its", "this", "that",
    "these", "those", "from", "into", "onto", "upon", "to", "in", "on", "at",
    "by", "of", "if", "or", "is", "be", "do", "does", "did", "but", "so",
    "eth", "weth", "usdc", "usdt", "dai", "wbtc", "btc", "sol", "uni", "aave",
    "wei", "gwei", "ens", "erc", "eip", "http", "https", "www", "com", "org",
}

# BIP-39 words that are heavily overrepresented in normal Web3 assistant commands.
# If an UN-CHECKSUMMED window has >= 3 of these, it is a user command, not a seed.
WEB3_COMMAND_BIP39_WORDS = {
    "account", "address", "always", "amount", "any", "approve",
    "balance", "before", "between", "can", "change", "check", "confirm",
    "contract", "convert", "enough", "explain", "fee", "gas", "give", "half",
    "have", "help", "how", "into", "limit", "link", "list", "make", "max",
    "more", "much", "need", "network", "now", "only", "order", "other", "page",
    "pay", "permit", "please", "pool", "prepare", "price", "quote", "rate",
    "send", "set", "show", "sign", "split", "swap", "tell", "than", "then",
    "token", "total", "trade", "transfer", "use", "user", "verify", "wallet",
    "want", "web", "what", "when", "where", "which", "who", "why", "will", "you",
}

# --------------------------------------------------------------------------- #
# BIP-39 wordlists
# --------------------------------------------------------------------------- #
LANGUAGES = (
    "english", "chinese_simplified", "chinese_traditional", "czech", "french",
    "italian", "japanese", "korean", "portuguese", "spanish", "russian", "turkish",
)
_LENIENT_LANGS = {"french", "spanish", "italian", "portuguese", "czech", "turkish"}
_WORDLIST_DIR = Path(__file__).with_name("wordlists")


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", s).lower()


def _strip_marks(s: str) -> str:
    return "".join(c for c in s if not unicodedata.combining(c))


def _load_wordlists() -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for lang in LANGUAGES:
        f = _WORDLIST_DIR / f"{lang}.txt"
        if not f.exists() and lang == "english":
            f = Path(__file__).with_name("bip39_english.txt")
        if not f.exists():
            if lang == "english":
                raise RuntimeError(f"missing required English BIP-39 wordlist: {f}")
            continue
        words = tuple(_norm(w) for w in f.read_text(encoding="utf-8").split())
        if len(words) == 2048 and len(set(words)) == 2048:
            out[lang] = words
        elif lang == "english":
            raise RuntimeError(f"invalid English BIP-39 wordlist {f}: expected 2048 unique words")
    return out


WORDLISTS = _load_wordlists()
WORD_INDEX = {lang: {w: i for i, w in enumerate(ws)} for lang, ws in WORDLISTS.items()}
WORDLIST = WORDLISTS["english"]


def _build_lenient() -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for lang in _LENIENT_LANGS:
        if lang not in WORD_INDEX:
            continue
        seen: dict[str, int] = {}
        dup: set[str] = set()
        for w, i in WORD_INDEX[lang].items():
            k = _strip_marks(w)
            if k in seen:
                dup.add(k)
            seen[k] = i
        out[lang] = {k: i for k, i in seen.items() if k not in dup and k not in WORD_INDEX[lang]}
    return out


LENIENT_INDEX = _build_lenient()


@lru_cache(maxsize=65536)
def _lookup(lang: str, token: str) -> int | None:
    if lang not in WORD_INDEX:
        return None
    key = _norm(token)
    idx = WORD_INDEX[lang].get(key)
    if idx is None and lang in LENIENT_INDEX:
        idx = LENIENT_INDEX[lang].get(_strip_marks(key))
    return idx


# --------------------------------------------------------------------------- #
# Data types
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Finding:
    kind: str
    start: int
    end: int
    confidence: str


@dataclass(frozen=True)
class ScanResult:
    clean_text: str
    findings: tuple[Finding, ...]

    @property
    def found(self) -> bool:
        return bool(self.findings)


# --------------------------------------------------------------------------- #
# 1. BIP-39 mnemonic detection
# --------------------------------------------------------------------------- #
_TOKEN_RE = re.compile(r"(?:[^\W\d_]|[\u0300-\u036f\u3099\u309a])+")
_NUMBERING_RE = re.compile(r"\d{1,3}\s*[.):\-]?")
_SENTENCE_PUNCT_RE = re.compile(r"[.:;!?]")
_BLANK_LINE_RE = re.compile(r"\n[ \t\r]*\n")
_LEADING_NUMBER_RE = re.compile(r"(?<![\w])\d{1,3}\s*[.):\-]\s*$")
MIN_DISTINCT_RATIO = 0.80


def is_valid_mnemonic(words: list[str], lang: str = "english") -> bool:
    n = len(words)
    if n not in VALID_MNEMONIC_LENGTHS:
        return False
    idxs = [_lookup(lang, w) for w in words]
    if any(i is None for i in idxs):
        return False
    bits = "".join(f"{i:011b}" for i in idxs)
    cs_len = n // 3
    ent_len = len(bits) - cs_len
    entropy = int(bits[:ent_len], 2).to_bytes(ent_len // 8, "big")
    digest = hashlib.sha256(entropy).digest()
    expected = f"{int.from_bytes(digest, 'big'):0256b}"[:cs_len]
    return bits[ent_len:] == expected


def _runs(masked: str, toks: list[tuple[int, int, str]]) -> list[tuple[int, int]]:
    runs, start = [], 0
    for i in range(1, len(toks)):
        gap = masked[toks[i - 1][1]:toks[i][0]]
        broken = len(gap) > MAX_WORD_GAP_CHARS or _SENTENCE_PUNCT_RE.search(_NUMBERING_RE.sub("", gap))
        if not broken and _BLANK_LINE_RE.search(gap):
            a_, b_ = toks[i - 1][2], toks[i][2]
            broken = a_[:1].isupper() and b_[:1].isupper() and not a_.isupper() and not b_.isupper()
        if broken:
            runs.append((start, i))
            start = i
    runs.append((start, len(toks)))
    return [r for r in runs if r[1] - r[0] >= MIN_WORDS]


def _is_likely_english_prose(words: list[str]) -> bool:
    """Distinguishes normal English Web3 sentences from a typo'd BIP-39 seed phrase
    when the cryptographic SHA-256 checksum fails."""
    low_words = [w.lower() for w in words]
    stopword_hits = sum(1 for w in low_words if w in PROSE_STOPWORDS_AND_TICKERS)
    if stopword_hits >= 2:
        return True
    command_hits = sum(1 for w in low_words if w in WEB3_COMMAND_BIP39_WORDS)
    if command_hits >= 3:
        return True
    return False


def _mnemonic_findings(masked: str) -> list[Finding]:
    toks = [(m.start(), m.end(), m.group()) for m in _TOKEN_RE.finditer(masked)]
    if len(toks) < MIN_WORDS:
        return []
    runs = _runs(masked, toks)
    if not runs:
        return []

    findings: list[Finding] = []
    for lang in WORDLISTS:
        idx = [_lookup(lang, t[2]) for t in toks]
        hit = [i is not None for i in idx]
        if sum(hit) < math.ceil(MATCH_RATIO * MIN_WORDS):
            continue

        windows: list[tuple[int, int]] = []
        for r0, r1 in runs:
            n = r1 - r0
            for size in range(MIN_WORDS, min(MAX_WORDS, n) + 1):
                need = math.ceil(MATCH_RATIO * size)
                count = sum(hit[r0:r0 + size])
                for i in range(0, n - size + 1):
                    if i > 0:
                        count += hit[r0 + i + size - 1] - hit[r0 + i - 1]
                    if count >= need:
                        windows.append((r0 + i, r0 + i + size - 1))
        if not windows:
            continue

        windows.sort()
        merged = [list(windows[0])]
        for a, b in windows[1:]:
            if a <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])

        for a0, b0 in merged:
            a, b = a0, b0
            while a <= b and not hit[a]:
                a += 1
            while b >= a and not hit[b]:
                b -= 1
            if b - a + 1 < MIN_WORDS - 2:
                continue
            if b - a + 1 < MIN_WORDS:
                a, b = max(a0, a - 1), min(b0, b + 1)
            if b - a + 1 < MIN_WORDS:
                continue
            words = [toks[i][2] for i in range(a, b + 1)]
            checksum_ok = any(
                is_valid_mnemonic(words[s:s + size], lang)
                for size in VALID_MNEMONIC_LENGTHS
                for s in range(0, len(words) - size + 1)
            )
            if not checksum_ok:
                if _is_likely_english_prose(words):
                    continue
                hit_idx = [idx[i] for i in range(a, b + 1) if idx[i] is not None]
                distinct = len(set(hit_idx))
                if distinct < HEURISTIC_MIN_DISTINCT or distinct / len(hit_idx) < MIN_DISTINCT_RATIO:
                    continue
            start = toks[a][0]
            m = _LEADING_NUMBER_RE.search(masked, max(0, start - 8), start)
            if m:
                start = m.start()
            findings.append(
                Finding("bip39_mnemonic", start, toks[b][1], "high" if checksum_ok else "medium")
            )
    return findings


# --------------------------------------------------------------------------- #
# 2-8. Key-material detectors
# --------------------------------------------------------------------------- #
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_MAP = {c: i for i, c in enumerate(_B58)}
_B58_CLASS = "1-9A-HJ-NP-Za-km-z"


def _b58decode(s: str) -> bytes | None:
    num = 0
    for ch in s:
        if ch not in _B58_MAP:
            return None
        num = num * 58 + _B58_MAP[ch]
    body = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\x00" * pad + body


def _b58check(s: str) -> bytes | None:
    raw = _b58decode(s)
    if raw is None or len(raw) < 5:
        return None
    payload, chk = raw[:-4], raw[-4:]
    if hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4] != chk:
        return None
    return payload


def _entropy(s: str) -> float:
    if not s:
        return 0.0
    freq = {c: s.count(c) for c in set(s)}
    return -sum(v / len(s) * math.log2(v / len(s)) for v in freq.values())


_HEX64_RE = re.compile(r"(?<![0-9A-Za-z])(?:0[xX])?([0-9A-Fa-f]{64})(?![0-9A-Za-z])")
_HEX128_RE = re.compile(r"(?<![0-9A-Za-z])(?:0[xX])?([0-9A-Fa-f]{128})(?![0-9A-Za-z])")
_HEX_GROUP_RE = re.compile(r"(?<![0-9A-Za-z])(0[xX])?([0-9A-Fa-f]{2,32})(?![0-9A-Za-z])")
_API_KEY_RE = re.compile(
    r"(?<![A-Za-z0-9_-])"
    r"(?:sk-(?:or-v1-|proj-|ant-)[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{20,}|tvly-[A-Za-z0-9_-]{16,})"
    r"(?![A-Za-z0-9_-])"
)
_B64_KEY32_RE = re.compile(r"(?<![A-Za-z0-9+/=])([A-Za-z0-9+/]{43}=)(?![A-Za-z0-9+/=])")
_WIF_RE = re.compile(rf"(?<![{_B58_CLASS}])[59cKL][{_B58_CLASS}]{{50,51}}(?![{_B58_CLASS}])")
_XPRV_RE = re.compile(rf"(?<![A-Za-z0-9])[xyztuv]prv[{_B58_CLASS}]{{100,115}}(?![{_B58_CLASS}])")
_SOLANA_RE = re.compile(rf"(?<![{_B58_CLASS}])[{_B58_CLASS}]{{86,88}}(?![{_B58_CLASS}])")
_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
    re.DOTALL,
)
_LABEL_RE = re.compile(
    r"(?i)\b(?:private[\s_-]*key|secret[\s_-]*key|seed[\s_-]*phrase|recovery[\s_-]*phrase|"
    r"mnemonic|secret[\s_-]*recovery[\s_-]*phrase|keystore[\s_-]*password)\b\s*(?:is\s*)?[:=]\s*([^\n]+)"
)
_KEYSTORE_MARKER_RE = re.compile(r'"ciphertext"\s*:', re.IGNORECASE)


def _spaced_hex64_findings(masked: str) -> list[Finding]:
    """Detect 64-hex private keys split across space/tab-separated hex groups."""
    groups: list[tuple[int, int, bool, str]] = [
        (m.start(), m.end(), bool(m.group(1)), m.group(2))
        for m in _HEX_GROUP_RE.finditer(masked)
    ]
    if len(groups) < 2:
        return []
    # Partition into maximal runs separated only by spaces or tabs.
    runs: list[list[tuple[int, int, bool, str]]] = []
    cur: list[tuple[int, int, bool, str]] = [groups[0]]
    for grp in groups[1:]:
        gap = masked[cur[-1][1]:grp[0]]
        if gap and all(ch in (" ", "\t") for ch in gap) and not grp[2]:
            cur.append(grp)
        else:
            if len(cur) >= 2:
                runs.append(cur)
            cur = [grp]
    if len(cur) >= 2:
        runs.append(cur)

    out: list[Finding] = []
    for run in runs:
        i = 0
        total = 0
        for j, grp in enumerate(run):
            total += len(grp[3])
            while total > 64 and i <= j:
                total -= len(run[i][3])
                i += 1
            if total == 64 and j > i:
                joined = "".join(g[3] for g in run[i : j + 1])
                if _entropy(joined.lower()) >= HEX64_MIN_ENTROPY:
                    out.append(Finding("hex_private_key", run[i][0], run[j][1], "medium"))
    return out


def _key_findings(masked: str) -> list[Finding]:
    out: list[Finding] = []

    for m in _API_KEY_RE.finditer(masked):
        out.append(Finding("api_key", m.start(), m.end(), "high"))

    if HEX64_ENABLED:
        for m in _HEX64_RE.finditer(masked):
            if _entropy(m.group(1).lower()) >= HEX64_MIN_ENTROPY:
                out.append(Finding("hex_private_key", m.start(), m.end(), "medium"))
        for m in _HEX128_RE.finditer(masked):
            if _entropy(m.group(1).lower()) >= HEX64_MIN_ENTROPY:
                out.append(Finding("bip39_seed_hex", m.start(), m.end(), "medium"))
        out.extend(_spaced_hex64_findings(masked))

    for m in _B64_KEY32_RE.finditer(masked):
        tok = m.group(1)
        if _entropy(tok) >= B64_KEY_MIN_ENTROPY and any(c.isdigit() for c in tok):
            try:
                raw = base64.b64decode(tok, validate=True)
                if len(raw) == 32:
                    out.append(Finding("base64_private_key", m.start(), m.end(), "medium"))
            except Exception:
                pass

    for m in _WIF_RE.finditer(masked):
        payload = _b58check(m.group())
        if payload and payload[0] in (0x80, 0xEF) and len(payload) in (33, 34):
            out.append(Finding("wif_private_key", m.start(), m.end(), "high"))

    for m in _XPRV_RE.finditer(masked):
        out.append(Finding("extended_private_key", m.start(), m.end(), "high"))

    for m in _SOLANA_RE.finditer(masked):
        raw = _b58decode(m.group())
        if raw is not None and len(raw) == 64:
            out.append(Finding("solana_keypair", m.start(), m.end(), "high"))

    for m in _PEM_RE.finditer(masked):
        out.append(Finding("pem_private_key", m.start(), m.end(), "high"))

    for m in _LABEL_RE.finditer(masked):
        out.append(Finding("labelled_secret", m.start(1), m.end(1), "medium"))

    out.extend(_keystore_findings(masked))
    return out


def _unmatched_open_brace_before(text: str, pos: int) -> int:
    depth = 0
    for i in range(pos - 1, -1, -1):
        c = text[i]
        if c == "}":
            depth += 1
        elif c == "{":
            if depth == 0:
                return i
            depth -= 1
    return -1


def _matching_close_brace(text: str, start: int) -> int:
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return len(text)


def _keystore_findings(masked: str) -> list[Finding]:
    out: list[Finding] = []
    for m in _KEYSTORE_MARKER_RE.finditer(masked):
        inner = _unmatched_open_brace_before(masked, m.start())
        if inner < 0:
            continue
        start = inner
        outer = _unmatched_open_brace_before(masked, inner)
        if outer >= 0 and re.search(r'"crypto"', masked[outer:inner], re.IGNORECASE):
            start = outer
        end = _matching_close_brace(masked, start)
        if re.search(r'"(?:kdf|cipher|mac|kdfparams)"', masked[start:end], re.IGNORECASE):
            out.append(Finding("json_keystore", start, end, "high"))
    return out


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def _merge(findings: list[Finding]) -> list[Finding]:
    if not findings:
        return []
    findings = sorted(findings, key=lambda f: (f.start, -f.end))
    merged = [findings[0]]
    for f in findings[1:]:
        last = merged[-1]
        if f.start <= last.end:
            conf = "high" if "high" in (f.confidence, last.confidence) else "medium"
            merged[-1] = Finding(last.kind, last.start, max(last.end, f.end), conf)
        else:
            merged.append(f)
    return merged


def _mask_tags(text: str) -> str:
    return TAG_RE.sub(lambda m: " " * len(m.group()), text)


def find_secrets(text: str) -> list[Finding]:
    masked = _mask_tags(text)
    masked = re.sub(r"[\u00a0\u2000-\u200a\u2028\u2029\u202f\u205f]", " ", masked)
    return _merge(_mnemonic_findings(masked) + _key_findings(masked))


def scan_and_redact(text: str, placeholder: str = "") -> ScanResult:
    # Strip zero-width invisible characters first so a key split by \u200b cannot evade detection
    text = ZERO_WIDTH_STRIP_RE.sub("", text)
    findings = find_secrets(text)
    if not findings:
        return ScanResult(text, ())

    parts: list[str] = []
    cursor = 0
    for f in findings:
        parts.append(text[cursor:f.start])
        if placeholder:
            parts.append(placeholder.format(kind=f.kind))
        parts.extend(m.group() for m in TAG_RE.finditer(text, f.start, f.end))
        cursor = f.end
    parts.append(text[cursor:])

    clean = re.sub(r"[ \t]{2,}", " ", "".join(parts))
    return ScanResult(clean, tuple(findings))


class RedactingFormatter(logging.Formatter):
    def __init__(self, inner: logging.Formatter | None = None):
        super().__init__()
        self._inner = inner or logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        return scan_and_redact(self._inner.format(record), "[REDACTED:{kind}]").clean_text


def install_log_redaction(logger: logging.Logger | None = None) -> None:
    logger = logger or logging.getLogger()
    for h in logger.handlers:
        if not isinstance(h.formatter, RedactingFormatter):
            h.setFormatter(RedactingFormatter(h.formatter))


if __name__ == "__main__":
    # Test 1: Normal Web3 prompt heavy on BIP-39 words (MUST SURVIVE UNTOUCHED)
    benign = "Please check my wallet balance before you approve or sign any token transfer"
    res1 = scan_and_redact(benign)
    assert not res1.found, f"False positive on benign prompt: {res1.findings}"
    print("Benign prompt survived:", res1.clean_text)

    # Test 2: Real 12-word BIP-39 seed + 0x private key with zero-width space injected
    seed_and_key = (
        "<user>My backup is abandon abandon abandon abandon abandon abandon "
        "abandon abandon abandon abandon abandon about and key "
        "0x4f3edf983ac636a65a842ce7c78d9aa7\u200b06d3b113bce9c46f30d7d21715b23b1d</user>"
    )
    res2 = scan_and_redact(seed_and_key, "[REDACTED:{kind}]")
    print("Redacted output:", res2.clean_text)
