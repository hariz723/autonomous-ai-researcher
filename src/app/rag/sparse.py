"""Deterministic BM25-compatible lexical sparse vector encoder for Qdrant IDF."""

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{1,63}")
_SUBTOKEN_SPLIT_RE = re.compile(r"[_.-]+")

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
    }
)


@dataclass(frozen=True)
class SparseVectorData:
    """Qdrant-compatible sparse vector representation."""

    indices: list[int]
    values: list[float]


def tokenize_lexical_terms(text: str) -> list[str]:
    """Extract normalized alphanumeric & technical identifier tokens."""
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        cleaned = raw.strip("._-")
        if len(cleaned) < 2 or cleaned in _STOPWORDS:
            continue
        tokens.append(cleaned)
        if any(sep in cleaned for sep in ("-", "_", ".")):
            for part in _SUBTOKEN_SPLIT_RE.split(cleaned):
                if len(part) >= 2 and part not in _STOPWORDS:
                    tokens.append(part)
    return tokens


def _hash_token_index(token: str) -> int:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=4).digest()
    idx = int.from_bytes(digest, "big") & 0x7FFFFFFF
    return idx if idx > 0 else 1


class SparseBM25Encoder:
    """Zero-dependency deterministic sparse encoder paired with Qdrant Modifier.IDF."""

    def encode_text(self, text: str) -> SparseVectorData:
        """Encode text into unique sorted sparse indices and sublinear TF weights."""
        tokens = tokenize_lexical_terms(text)
        if not tokens:
            return SparseVectorData(indices=[], values=[])

        counts = Counter(tokens)
        hashed_weights: dict[int, float] = {}
        for token, tf in counts.items():
            idx = _hash_token_index(token)
            weight = 1.0 + math.log(float(tf))
            # Accumulate cleanly on rare 31-bit hash collisions
            hashed_weights[idx] = hashed_weights.get(idx, 0.0) + weight

        sorted_items = sorted(hashed_weights.items(), key=lambda pair: pair[0])
        return SparseVectorData(
            indices=[idx for idx, _ in sorted_items],
            values=[round(val, 6) for _, val in sorted_items],
        )

    def encode_batch(self, texts: list[str]) -> list[SparseVectorData]:
        """Encode a batch of chunk texts into sparse vectors."""
        return [self.encode_text(t) for t in texts]
