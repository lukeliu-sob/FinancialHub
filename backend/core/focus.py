"""Deterministic Focus Item ranking for the Watchlist view (REQ-FH-024).

No LLM is involved. For each Intelligence Item in the window, the relevance score to a
Watchlist instrument is 1.0 when the item's related_symbols contain the instrument, and
otherwise the TF-IDF cosine similarity between the item text (title + text) and the
instrument profile (code + English name). Near-duplicate items (64-bit SimHash of the
normalized title within 3 bits) collapse into one Focus Item with a source count.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from backend.core.models import CredibilityTier, IntelligenceItem

FOCUS_WINDOW = timedelta(hours=72)
# REQ-FH-024: calibrated on 1,012 news items (docs/architecture/m4-instrument-search-and-focus-plan.md section 9).
FOCUS_SCORE_THRESHOLD = 0.05
FOCUS_MAX_ITEMS = 10
SIMHASH_MAX_DISTANCE = 3
ITEM_TEXT_MAX_CHARS = 1000

TIER_ORDER = {CredibilityTier.T1_OFFICIAL: 0, CredibilityTier.T2_MEDIA: 1, CredibilityTier.T3_SOCIAL: 2}

_TOKEN_RE = re.compile(r"[a-z0-9]+")
STOPWORDS = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the this to was were will with "
    "after before over under into about than then but not no new says said".split()
)
# Legal-form suffixes removed from instrument names before building the profile.
NAME_SUFFIXES = frozenset(
    "inc incorporated corp corporation co company ltd limited plc llc lp holdings holding group "
    "class a b c ordinary shares share common stock adr ads sa nv ag se trust com net org".split()
)


@dataclass(frozen=True)
class InstrumentProfile:
    symbol: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class FocusItem:
    item: IntelligenceItem
    symbol: str
    score: float
    matched_terms: tuple[str, ...]
    source_count: int
    sources: tuple[str, ...]
    duplicate_count: int


@dataclass
class _Scored:
    item: IntelligenceItem
    symbol: str
    score: float
    matched_terms: tuple[str, ...]
    simhash: int | None
    sources: set[str] = field(default_factory=set)
    duplicates: int = 1


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in STOPWORDS and len(t) > 1]


def build_profile(symbol: str, name_en: str | None) -> InstrumentProfile:
    code = symbol.split(".", 1)[0].lower()
    terms = [code]
    for tok in tokenize(name_en or ""):
        if tok not in NAME_SUFFIXES and tok not in terms:
            terms.append(tok)
    return InstrumentProfile(symbol=symbol, terms=tuple(terms))


def _item_tokens(item: IntelligenceItem) -> list[str]:
    return tokenize(f"{item.title} {item.raw_text[:ITEM_TEXT_MAX_CHARS]}")


def _tfidf(counts: Counter[str], idf: dict[str, float]) -> dict[str, float]:
    return {t: (1.0 + math.log(c)) * idf[t] for t, c in counts.items() if t in idf}


def _cosine(a: dict[str, float], b: dict[str, float]) -> tuple[float, tuple[str, ...]]:
    if not a or not b:
        return 0.0, ()
    shared = [t for t in a if t in b]
    if not shared:
        return 0.0, ()
    dot = sum(a[t] * b[t] for t in shared)
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    contributions = sorted(shared, key=lambda t: (-(a[t] * b[t]), t))
    return (dot / norm if norm else 0.0), tuple(contributions[:5])


def simhash64(text: str) -> int | None:
    tokens = tokenize(text)
    if not tokens:
        return None
    weights = [0] * 64
    for tok, cnt in Counter(tokens).items():
        h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest(), "big")
        for bit in range(64):
            weights[bit] += cnt if (h >> bit) & 1 else -cnt
    return sum(1 << bit for bit in range(64) if weights[bit] > 0)


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def rank_focus_items(
    items: list[IntelligenceItem],
    profiles: list[InstrumentProfile],
    *,
    now: datetime,
    window: timedelta = FOCUS_WINDOW,
    threshold: float = FOCUS_SCORE_THRESHOLD,
    max_items: int = FOCUS_MAX_ITEMS,
    max_distance: int = SIMHASH_MAX_DISTANCE,
) -> list[FocusItem]:
    if not profiles:
        return []
    cutoff = now - window
    candidates = sorted(
        (i for i in items if cutoff <= i.published_at <= now),
        key=lambda i: i.content_hash,
    )
    if not candidates:
        return []

    doc_counts = [Counter(_item_tokens(i)) for i in candidates]
    profile_counts = [Counter(p.terms) for p in profiles]
    corpus = doc_counts + profile_counts
    n_docs = len(corpus)
    df: Counter[str] = Counter()
    for counts in corpus:
        df.update(counts.keys())
    idf = {t: math.log((1 + n_docs) / (1 + d)) + 1.0 for t, d in df.items()}
    profile_vecs = [_tfidf(c, idf) for c in profile_counts]

    scored: list[_Scored] = []
    for item, counts in zip(candidates, doc_counts):
        doc_vec = _tfidf(counts, idf)
        best: tuple[float, str, tuple[str, ...]] | None = None
        for profile, pvec in zip(profiles, profile_vecs):
            if profile.symbol in item.related_symbols:
                score, terms = 1.0, (profile.symbol,)
            else:
                score, terms = _cosine(doc_vec, pvec)
            if best is None or score > best[0] or (score == best[0] and profile.symbol < best[1]):
                best = (score, profile.symbol, terms)
        if best is None or best[0] < threshold:
            continue
        scored.append(
            _Scored(
                item=item,
                symbol=best[1],
                score=round(best[0], 6),
                matched_terms=best[2],
                simhash=simhash64(item.title),
                sources={item.source_id},
            )
        )

    scored.sort(
        key=lambda s: (
            -s.score,
            TIER_ORDER[s.item.credibility_tier],
            -s.item.published_at.timestamp(),
            s.item.content_hash,
        )
    )

    clusters: list[_Scored] = []
    for s in scored:
        target = None
        if s.simhash is not None:
            for rep in clusters:
                if rep.simhash is not None and hamming(rep.simhash, s.simhash) <= max_distance:
                    target = rep
                    break
        if target is None:
            clusters.append(s)
        else:
            target.sources.add(s.item.source_id)
            target.duplicates += 1

    return [
        FocusItem(
            item=c.item,
            symbol=c.symbol,
            score=c.score,
            matched_terms=c.matched_terms,
            source_count=len(c.sources),
            sources=tuple(sorted(c.sources)),
            duplicate_count=c.duplicates,
        )
        for c in clusters[:max_items]
    ]
