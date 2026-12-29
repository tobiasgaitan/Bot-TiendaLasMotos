"""
Semantic Cache Service
Pure Python implementation for caching semantic query results to mitigate latency.
"""

import logging
import re
import time
import unicodedata
from typing import Callable, Dict, Optional, Tuple, List, Set
from collections import Counter

logger = logging.getLogger(__name__)

# [BOT-BUILD-FRONTERA-WEB-BONO-001] TTL de la caché semántica: 5 minutos.
# WHY: la respuesta cacheada puede contener un precio contado bonificado; sin
# TTL, un bono vencido seguiría sirviéndose indefinidamente mientras viva el
# proceso (el catálogo se mantiene en memoria con cache de larga vida).
DEFAULT_CACHE_TTL_SECONDS = 300.0

class SemanticCacheService:
    """
    Provides an in-memory cache for catalog search queries.
    Uses pure Python token-based overlap similarity (Jaccard / TF-IDF light) 
    to evaluate semantic equivalence without external libraries.
    """

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        now_fn: Optional[Callable[[], float]] = None,
    ):
        # Dictionary storing normalized query -> Markdown string response
        self._cache: Dict[str, str] = {}
        # Timestamps (reloj inyectable, monotonic por defecto) por query normalizada
        self._timestamps: Dict[str, float] = {}
        self._ttl_seconds = float(ttl_seconds)
        self._now: Callable[[], float] = now_fn or time.monotonic
        logger.info("🧠 SemanticCacheService initialized (In-Memory, TTL=%.0fs)", self._ttl_seconds)

    def _is_expired(self, norm_query: str, now: float) -> bool:
        """True si la entrada no tiene timestamp o ya cumplió el TTL."""
        created_at = self._timestamps.get(norm_query)
        if created_at is None:
            return True
        return (now - created_at) >= self._ttl_seconds

    def _purge_expired(self, now: float) -> None:
        """Elimina entradas vencidas de cache y timestamps."""
        expired = [key for key in self._cache if self._is_expired(key, now)]
        for key in expired:
            self._cache.pop(key, None)
            self._timestamps.pop(key, None)
        if expired:
            logger.debug("🧹 Semantic cache purged %d expired entries.", len(expired))

    def _normalize_text(self, text: str) -> str:
        """Lowercases, removes accents, and non-alphanumeric chars."""
        if not text:
            return ""
        text = str(text).lower()
        text = ''.join(c for c in unicodedata.normalize('NFD', text) if unicodedata.category(c) != 'Mn')
        text = re.sub(r'[^a-z0-9\s]', ' ', text)
        return text

    def _tokenize(self, text: str) -> Set[str]:
        """Extracts unique tokens excluding basic stop words."""
        norm_text = self._normalize_text(text)
        tokens = norm_text.split()
        stop_words = {"una", "un", "moto", "motos", "busco", "la", "el", "de", "las", "los", "con", "en", "para", "y", "o"}
        return set(t for t in tokens if t not in stop_words)

    def _calculate_similarity(self, query1: str, query2: str) -> float:
        """
        Calculates similarity using difflib.SequenceMatcher.
        Provides a solid, fast pure-Python semantic overlap score.
        """
        import difflib
        norm_q1 = self._normalize_text(query1).strip()
        norm_q2 = self._normalize_text(query2).strip()
        
        if not norm_q1 or not norm_q2:
            return 0.0

        return difflib.SequenceMatcher(None, norm_q1, norm_q2).ratio()

    def get(self, query: str, threshold: float = 0.85) -> Tuple[Optional[str], float]:
        """
        Retrieves a cached markdown response if the semantic similarity > threshold.
        """
        if not query or not self._cache:
            return None, 0.0

        self._purge_expired(self._now())
        if not self._cache:
            return None, 0.0

        best_score = 0.0
        best_match_key = None

        # Check exact match first for O(1) performance
        norm_query = self._normalize_text(query).strip()
        if norm_query in self._cache:
            return self._cache[norm_query], 1.0

        for cached_query, response in self._cache.items():
            score = self._calculate_similarity(query, cached_query)
            if score > best_score:
                best_score = score
                best_match_key = cached_query

        if best_score >= threshold and best_match_key is not None:
            return self._cache[best_match_key], best_score

        return None, best_score

    def set(self, query: str, response: str) -> None:
        """
        Stores the Markdown response in the cache.
        """
        if not query or not response:
            return
            
        norm_query = self._normalize_text(query).strip()
        if not norm_query:
            return
            
        self._cache[norm_query] = response
        self._timestamps[norm_query] = self._now()
        logger.debug(f"💾 Saved query '{query}' to semantic cache.")

    def clear(self) -> None:
        """Clears the cache."""
        self._cache.clear()
        self._timestamps.clear()
        logger.info("🧹 Semantic cache cleared.")
