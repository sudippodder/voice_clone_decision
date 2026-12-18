import math
import re
import threading
import time
import httpx
from openai import OpenAI
from sqlalchemy import func, select
from .config import settings
from .db import SessionLocal
from .models import KnowledgeChunk

# Common conversational stopwords to ignore in keyword overlap scoring
STOPWORDS = {
    "what", "about", "the", "how", "are", "you", "can", "explain", "tell", "me",
    "is", "in", "of", "for", "to", "a", "an", "and", "or", "with", "this", "that",
    "does", "do", "we", "our", "it", "there", "please", "give", "any", "information",
    "why", "when", "where", "which", "who", "whom", "whose", "their", "they", "them",
    "i", "my", "your", "yours", "us", "he", "she", "him", "her", "his", "say", "said",
    "speak", "know"
}

_EMBED_CACHE: dict[str, list[float]] = {}
_CACHE_LOCK = threading.Lock()

# Pre-normalized chunk cache per client_id: {client_id: {"sig": (count, max_id), "items": [...]}}
_CHUNK_CACHE: dict[int, dict] = {}

# Persistent pooled OpenAI clients to avoid repeating TCP+TLS handshakes on every search
_EMBED_CLIENT: OpenAI | None = None
_EMBED_CLIENT_DIRECT: OpenAI | None = None
_FORCE_DIRECT_EMBED_HTTP: bool = False


def _get_embed_client(direct: bool = False) -> OpenAI:
    global _EMBED_CLIENT, _EMBED_CLIENT_DIRECT
    api_key = settings.embedding_api_key or settings.openai_api_key
    base_url = settings.embedding_base_url or settings.openai_base_url
    if direct:
        if _EMBED_CLIENT_DIRECT is None:
            http_cli = httpx.Client(trust_env=False, timeout=20.0)
            _EMBED_CLIENT_DIRECT = OpenAI(api_key=api_key, base_url=base_url, http_client=http_cli)
        return _EMBED_CLIENT_DIRECT
    if _EMBED_CLIENT is None:
        http_cli = httpx.Client(timeout=20.0)
        _EMBED_CLIENT = OpenAI(api_key=api_key, base_url=base_url, http_client=http_cli)
    return _EMBED_CLIENT


def invalidate_chunk_cache(client_id: int | None = None):
    with _CACHE_LOCK:
        if client_id is None:
            _CHUNK_CACHE.clear()
        else:
            _CHUNK_CACHE.pop(client_id, None)


def _normalize_vector(vec: list[float] | None) -> list[float] | None:
    if not vec:
        return None
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        return None
    return [x / norm for x in vec]


def embed_text_with_meta(content: str) -> tuple[list[float] | None, dict]:
    global _FORCE_DIRECT_EMBED_HTTP
    t0 = time.perf_counter()
    meta = {"embedding_ms": 0.0, "embed_cache_hit": False, "proxy_retry": False, "error": None}
    api_key = settings.embedding_api_key or settings.openai_api_key
    base_url = settings.embedding_base_url or settings.openai_base_url
    if not api_key or not content.strip():
        return None, meta
    cache_key = content.strip().lower()[:500]
    with _CACHE_LOCK:
        cached = _EMBED_CACHE.get(cache_key)
    if cached is not None:
        meta["embed_cache_hit"] = True
        meta["embedding_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return cached, meta

    model_to_use = settings.embedding_model
    # If using xAI/Grok directly and embedding model is still default text-embedding-3-small
    if "x.ai" in (base_url or "").lower() and "text-embedding" in model_to_use.lower():
        model_to_use = "grok-embedding-small"

    try:
        client = _get_embed_client(direct=_FORCE_DIRECT_EMBED_HTTP)
        response = client.embeddings.create(model=model_to_use, input=content[:8000])
        emb = response.data[0].embedding
        with _CACHE_LOCK:
            if len(_EMBED_CACHE) > 500:
                _EMBED_CACHE.clear()
            _EMBED_CACHE[cache_key] = emb
        meta["embedding_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return emb, meta
    except Exception as err:
        if "connect" in str(err).lower() and not _FORCE_DIRECT_EMBED_HTTP:
            meta["proxy_retry"] = True
            try:
                direct_client = _get_embed_client(direct=True)
                response = direct_client.embeddings.create(model=model_to_use, input=content[:8000])
                emb = response.data[0].embedding
                _FORCE_DIRECT_EMBED_HTTP = True
                with _CACHE_LOCK:
                    _EMBED_CACHE[cache_key] = emb
                meta["embedding_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                return emb, meta
            except Exception as direct_err:
                meta["error"] = str(direct_err)
        else:
            meta["error"] = str(err)
        print(f"Warning: Failed to generate embedding with model {model_to_use}: {err}")
        meta["embedding_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return None, meta


def embed_text(content: str) -> list[float] | None:
    emb, _ = embed_text_with_meta(content)
    return emb

def split_content_into_chunks(content: str, max_chars: int = 1200, overlap: int = 150) -> list[str]:
    """Splits document content naturally by paragraphs or sentences while preserving context boundaries."""
    paragraphs = re.split(r"\n\s*\n", content.strip())
    chunks: list[str] = []
    current = ""

    for p in paragraphs:
        p_clean = p.strip()
        if not p_clean:
            continue
        if len(current) + len(p_clean) + 2 <= max_chars:
            current = (current + "\n\n" + p_clean) if current else p_clean
        else:
            if current:
                chunks.append(current)
            if len(p_clean) <= max_chars:
                current = p_clean
            else:
                # Fallback for huge paragraphs without double newlines: split on sentence boundaries
                sentences = re.split(r"(?<=[.!?])\s+", p_clean)
                sub_chunk = ""
                for s in sentences:
                    if len(sub_chunk) + len(s) + 1 <= max_chars:
                        sub_chunk = (sub_chunk + " " + s) if sub_chunk else s
                    else:
                        if sub_chunk:
                            chunks.append(sub_chunk)
                        sub_chunk = s
                current = sub_chunk

    if current:
        chunks.append(current)

    # Fallback to sliding window if content could not be chunked
    if not chunks:
        chunks = [content[i:i+max_chars] for i in range(0, len(content), max_chars - overlap) if content[i:i+max_chars].strip()]

    return chunks

def save_chunks(client_id: int, source_name: str, content: str) -> int:
    chunks = split_content_into_chunks(content)
    db = SessionLocal()
    try:
        for idx, chunk in enumerate(chunks):
            embedding = embed_text(chunk)
            db.add(KnowledgeChunk(
                client_id=client_id,
                source_name=source_name,
                chunk_index=idx,
                content=chunk,
                embedding=embedding
            ))
        db.commit()
        invalidate_chunk_cache(client_id)
        return len(chunks)
    finally:
        db.close()


def _get_client_chunks_cached(client_id: int) -> tuple[list[dict], bool, float, float]:
    """Loads client chunks with precomputed normalized text, word sets, and unit embeddings.
    Validates freshness via lightweight (COUNT, MAX(id)) query to avoid transferring MBs on every turn.
    Returns (items, cache_hit, db_check_ms, db_load_ms).
    """
    t_check = time.perf_counter()
    db = SessionLocal()
    try:
        cnt, max_id = db.execute(
            select(func.count(KnowledgeChunk.id), func.max(KnowledgeChunk.id)).where(
                KnowledgeChunk.client_id == client_id
            )
        ).one()
        sig = (int(cnt or 0), int(max_id or 0))
        db_check_ms = round((time.perf_counter() - t_check) * 1000, 1)

        with _CACHE_LOCK:
            cached = _CHUNK_CACHE.get(client_id)
            if cached is not None and cached["sig"] == sig:
                return cached["items"], True, db_check_ms, 0.0

        t_load = time.perf_counter()
        all_chunks = db.execute(
            select(KnowledgeChunk).where(KnowledgeChunk.client_id == client_id)
        ).scalars().all()

        items: list[dict] = []
        for c in all_chunks:
            norm_alpha = re.sub(r"[^\w\s]", " ", c.content.lower())
            norm_phrase = re.sub(r"\s+", " ", norm_alpha)
            doc_words = set(norm_phrase.split())
            long_words = {dw for dw in doc_words if len(dw) >= 4}
            items.append({
                "id": c.id,
                "source": c.source_name or "upload",
                "content": c.content,
                "norm_phrase": norm_phrase,
                "doc_words": doc_words,
                "long_words": long_words,
                "norm_vec": _normalize_vector(c.embedding),
            })

        with _CACHE_LOCK:
            if len(_CHUNK_CACHE) > 100:
                _CHUNK_CACHE.clear()
            _CHUNK_CACHE[client_id] = {"sig": sig, "items": items}

        db_load_ms = round((time.perf_counter() - t_load) * 1000, 1)
        return items, False, db_check_ms, db_load_ms
    finally:
        db.close()


def search_chunks_with_meta(
    client_id: int, query: str, limit: int = 4, min_similarity: float = 0.28
) -> tuple[list[dict], dict]:
    """Optimized hybrid (vector + lexical) search returning (results, timing_meta)."""
    t_total = time.perf_counter()
    meta: dict = {
        "embedding_ms": 0.0,
        "embed_cache_hit": False,
        "proxy_retry": False,
        "db_check_ms": 0.0,
        "db_load_ms": 0.0,
        "scoring_ms": 0.0,
        "chunk_cache_hit": False,
        "chunks_scanned": 0,
        "search_total_ms": 0.0,
    }
    try:
        embedding, embed_meta = embed_text_with_meta(query)
        query_norm_vec = _normalize_vector(embedding)
        meta["embedding_ms"] = embed_meta.get("embedding_ms", 0.0)
        meta["embed_cache_hit"] = embed_meta.get("embed_cache_hit", False)
        meta["proxy_retry"] = embed_meta.get("proxy_retry", False)

        # 1. Normalized phrase for punctuation-insensitive matching (removes colons, hyphens, quotes, newlines)
        clean_q_alpha = re.sub(r"[^\w\s]", " ", query.lower())
        clean_q_phrase = re.sub(r"\s+", " ", clean_q_alpha).strip()

        # 2. Extract substantive query keywords (filtering stopwords)
        q_tokens = [w for w in clean_q_phrase.split() if len(w) >= 3 and w not in STOPWORDS]
        if not q_tokens:
            q_tokens = [w for w in clean_q_phrase.split() if len(w) >= 3]

        items, cache_hit, db_check_ms, db_load_ms = _get_client_chunks_cached(client_id)
        meta["chunk_cache_hit"] = cache_hit
        meta["db_check_ms"] = db_check_ms
        meta["db_load_ms"] = db_load_ms
        meta["chunks_scanned"] = len(items)

        t_score = time.perf_counter()
        chunks_dict: dict[int, dict] = {}
        min_required = 1 if len(q_tokens) <= 2 else max(2, int(len(q_tokens) * 0.5))
        token_stems = [
            (qw, qw[:5] if len(qw) >= 6 else (qw[:4] if len(qw) >= 4 else qw))
            for qw in q_tokens
        ]

        for item in items:
            cid = item["id"]
            # 1. Semantic Vector Similarity (fast dot product on pre-normalized unit vectors)
            item_vec = item["norm_vec"]
            if query_norm_vec is not None and item_vec is not None:
                sim = sum(a * b for a, b in zip(item_vec, query_norm_vec))
                if sim >= min_similarity:
                    chunks_dict[cid] = {
                        "id": cid,
                        "source": item["source"],
                        "content": item["content"],
                        "similarity": round(sim, 3),
                    }

            # 2. Resilient Lexical Matching (exact phrase + stemmed keywords)
            if len(clean_q_phrase) >= 3:
                norm_content_phrase = item["norm_phrase"]

                # Case A: Exact phrase match
                if len(clean_q_phrase) >= 5 and clean_q_phrase in norm_content_phrase:
                    exact_sim = 0.95
                    if cid in chunks_dict:
                        chunks_dict[cid]["similarity"] = max(chunks_dict[cid]["similarity"], exact_sim)
                    else:
                        chunks_dict[cid] = {
                            "id": cid,
                            "source": item["source"],
                            "content": item["content"],
                            "similarity": exact_sim,
                        }

                # Case B: Substantive token overlap with morphological stem support
                elif token_stems:
                    doc_words = item["doc_words"]
                    long_words = item["long_words"]
                    matched = 0
                    for qw, stem in token_stems:
                        if qw in doc_words or any(
                            dw.startswith(stem) or qw.startswith(dw[:4]) for dw in long_words
                        ):
                            matched += 1

                    if matched >= min_required:
                        overlap_ratio = matched / len(q_tokens)
                        lex_sim = round(0.55 + 0.35 * overlap_ratio, 3)
                        if cid in chunks_dict:
                            chunks_dict[cid]["similarity"] = max(chunks_dict[cid]["similarity"], lex_sim)
                        else:
                            chunks_dict[cid] = {
                                "id": cid,
                                "source": item["source"],
                                "content": item["content"],
                                "similarity": lex_sim,
                            }

        ranked = sorted(chunks_dict.values(), key=lambda x: x["similarity"], reverse=True)
        meta["scoring_ms"] = round((time.perf_counter() - t_score) * 1000, 1)
        meta["search_total_ms"] = round((time.perf_counter() - t_total) * 1000, 1)
        return [
            {
                "source": r["source"],
                "content": r["content"],
                "similarity": r["similarity"],
            }
            for r in ranked[:limit]
        ], meta
    except Exception as e:
        print(f"Warning in search_chunks: {e}")
        meta["search_total_ms"] = round((time.perf_counter() - t_total) * 1000, 1)
        return [], meta


def search_chunks(client_id: int, query: str, limit: int = 4, min_similarity: float = 0.28) -> list[dict]:
    """Optimized hybrid (vector + lexical) search for client knowledge chunks.
    Combines dense semantic vector search with punctuation-insensitive, stem-aware keyword matching.
    """
    results, _ = search_chunks_with_meta(client_id, query, limit=limit, min_similarity=min_similarity)
    return results
