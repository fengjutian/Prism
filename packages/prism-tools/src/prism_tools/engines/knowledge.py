"""BM25 retrieval with source citations, optional vectors and a SQLite index."""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import sqlite3
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path, PurePath

from prism_tools.engines.shared.text import encoding

try:
    import jieba
except ImportError:
    jieba = None

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

_MAX_TEXT_BYTES = 1024**2
_MAX_PDF_BYTES = 8 * 1024**2
_MAX_TEXT_CHARS = 1024**2
_CHUNK_SIZE = 1000
_RESULT_LIMIT = 20
_TERM_LIMIT = 200
_WORD = re.compile(r"[a-z0-9_]+")
_CJK = re.compile(r"[\u3400-\u9fff]+")
_TOKEN_CHAR = re.compile(r"[a-z0-9_\u3400-\u9fff]")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    path TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    page INTEGER,
    text TEXT NOT NULL,
    PRIMARY KEY (path, chunk_index),
    FOREIGN KEY (path) REFERENCES documents(path) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS embeddings (
    path TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    model TEXT NOT NULL,
    vector TEXT NOT NULL,
    PRIMARY KEY (path, chunk_index, model),
    FOREIGN KEY (path, chunk_index) REFERENCES chunks(path, chunk_index) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS embeddings_model_path ON embeddings (model, path);
"""


@dataclass(frozen=True)
class _Chunk:
    path: str
    index: int
    text: str
    start: int
    end: int
    start_line: int
    end_line: int
    page: int | None
    cached: bool = False


def _cjk_tokens(text):
    tokens = []
    for run in _CJK.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[index : index + 2] for index in range(len(run) - 1))
    return tokens


def tokens(text):
    """Tokenize Latin words and CJK bigrams; jieba is used when installed."""
    lowered = text.casefold()
    if jieba is not None:
        return [
            part for part in (token.strip() for token in jieba.lcut(lowered)) if part and _TOKEN_CHAR.search(part)
        ]
    return [*_WORD.findall(lowered), *_cjk_tokens(lowered)]


def _decode(body):
    return body.decode(encoding(body) or "utf-8")


def _line_starts(text):
    return [0, *(match.end() for match in re.finditer("\n", text))]


def _split_spans(text):
    spans = []
    start = 0
    while start < len(text):
        end = min(start + _CHUNK_SIZE, len(text))
        if end < len(text):
            cut = text.rfind("\n", start, end)
            if cut >= start + _CHUNK_SIZE // 2:
                end = cut + 1
        spans.append((start, end))
        start = end
    return spans


def _segment_chunks(path, text, page):
    line_starts = _line_starts(text)
    chunks = []
    for start, end in _split_spans(text):
        snippet = text[start:end]
        if not snippet.strip():
            continue
        chunks.append(
            _Chunk(
                path=path,
                index=len(chunks),
                text=snippet,
                start=start,
                end=end,
                start_line=bisect_right(line_starts, start),
                end_line=bisect_right(line_starts, max(start, end - 1)),
                page=page,
            )
        )
    return chunks


def _pdf_segments(body):
    if PdfReader is None:
        raise ImportError("Install prism-tools[office] for PDF knowledge input")
    if len(body) > _MAX_PDF_BYTES:
        raise ValueError("PDF input exceeds 8 MiB")
    reader = PdfReader(io.BytesIO(body))
    if getattr(reader, "is_encrypted", False):
        raise ValueError("Encrypted PDF is not supported")
    if not 1 <= len(reader.pages) <= 500:
        raise ValueError("PDF must contain 1-500 pages")
    return [(page.extract_text() or "", number) for number, page in enumerate(reader.pages, 1)]


def _text_segments(body):
    if len(body) > _MAX_TEXT_BYTES:
        raise ValueError("Text input exceeds 1 MiB")
    text = _decode(body)
    if "\f" in text:
        return [(part, number) for number, part in enumerate(text.split("\f"), 1)]
    return [(text, None)]


class _KnowledgeStore:
    def __init__(self, path):
        self.path = str(path)
        self._connection = None

    def __enter__(self):
        path = Path(self.path)
        if path.parent != Path("."):
            path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.path)
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._connection.execute("PRAGMA synchronous = NORMAL")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        self._connection.executescript(_SCHEMA)
        return self

    def __exit__(self, *_):
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def get_chunks(self, path, sha256):
        row = self._connection.execute("SELECT sha256 FROM documents WHERE path = ?", (path,)).fetchone()
        if row is None or row[0] != sha256:
            return None
        rows = self._connection.execute(
            "SELECT chunk_index, text, start, end, start_line, end_line, page "
            "FROM chunks WHERE path = ? ORDER BY chunk_index",
            (path,),
        ).fetchall()
        return [
            _Chunk(
                path=path,
                index=row[0],
                text=row[1],
                start=row[2],
                end=row[3],
                start_line=row[4],
                end_line=row[5],
                page=row[6],
                cached=True,
            )
            for row in rows
        ]

    def put_chunks(self, path, sha256, chunks):
        self._connection.execute("DELETE FROM documents WHERE path = ?", (path,))
        self._connection.execute("INSERT INTO documents(path, sha256) VALUES (?, ?)", (path, sha256))
        self._connection.executemany(
            "INSERT INTO chunks(path, chunk_index, start, end, start_line, end_line, page, text) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    path,
                    chunk.index,
                    chunk.start,
                    chunk.end,
                    chunk.start_line,
                    chunk.end_line,
                    chunk.page,
                    chunk.text,
                )
                for chunk in chunks
            ],
        )
        self._connection.commit()

    def get_vectors(self, chunks, model):
        result = [None] * len(chunks)
        by_path = {}
        for index, chunk in enumerate(chunks):
            by_path.setdefault(chunk.path, []).append((index, chunk.index))
        for path, entries in by_path.items():
            rows = self._connection.execute(
                "SELECT chunk_index, vector FROM embeddings WHERE model = ? AND path = ?",
                (model, path),
            ).fetchall()
            mapping = {chunk_index: json.loads(vector) for chunk_index, vector in rows}
            for index, chunk_index in entries:
                result[index] = mapping.get(chunk_index)
        return result

    def put_vectors(self, chunks, model, vectors):
        self._connection.executemany(
            "INSERT OR REPLACE INTO embeddings(path, chunk_index, model, vector) VALUES (?, ?, ?, ?)",
            [
                (chunk.path, chunk.index, model, json.dumps(vector))
                for chunk, vector in zip(chunks, vectors, strict=True)
            ],
        )
        self._connection.commit()


def _load_chunks(paths, reader, store=None, persist=False):
    chunks = []
    text_bytes = 0
    pdf_bytes = 0
    text_chars = 0
    for path in paths:
        body = reader(path)
        is_pdf = PurePath(path).suffix.lower() == ".pdf"
        if is_pdf:
            pdf_bytes += len(body)
            if pdf_bytes > _MAX_PDF_BYTES:
                raise ValueError("PDF inputs exceed 8 MiB")
        else:
            text_bytes += len(body)
            if text_bytes > _MAX_TEXT_BYTES:
                raise ValueError("Text inputs exceed 1 MiB")
        digest = hashlib.sha256(body).hexdigest()
        if store is not None:
            cached = store.get_chunks(path, digest)
            if cached is not None:
                text_chars += sum(len(chunk.text) for chunk in cached)
                if text_chars > _MAX_TEXT_CHARS:
                    raise ValueError("Extracted text exceeds 1 MiB")
                chunks.extend(cached)
                continue
        segments = _pdf_segments(body) if is_pdf else _text_segments(body)
        fresh = []
        for text, page in segments:
            text_chars += len(text)
            if text_chars > _MAX_TEXT_CHARS:
                raise ValueError("Extracted text exceeds 1 MiB")
            fresh.extend(_segment_chunks(path, text, page))
        if store is not None and persist:
            store.put_chunks(path, digest, fresh)
        chunks.extend(fresh)
    return chunks


class _Retrieval:
    def __init__(self, chunks):
        self.chunks = chunks
        self.terms = [Counter(tokens(chunk.text)) for chunk in chunks]
        self.df = Counter()
        self.lengths = []
        for counts in self.terms:
            self.df.update(counts.keys())
            self.lengths.append(sum(counts.values()))
        self.average_length = sum(self.lengths) / len(self.lengths) if self.lengths else 0.0

    def bm25(self, query_terms):
        count = len(self.chunks)
        scores = [0.0] * count
        if not count or self.average_length <= 0:
            return scores
        k1, b = 1.5, 0.75
        for term in set(query_terms):
            df = self.df.get(term, 0)
            if not df:
                continue
            idf = math.log(1 + (count - df + 0.5) / (df + 0.5))
            for index, terms in enumerate(self.terms):
                tf = terms.get(term, 0)
                if not tf:
                    continue
                length = self.lengths[index]
                denominator = tf + k1 * (1 - b + b * length / self.average_length)
                scores[index] += idf * tf * (k1 + 1) / denominator
        return scores


def _embed(embed, texts):
    vectors = embed(texts)
    if vectors is None or len(vectors) != len(texts):
        raise ValueError("Embedding callback must return one vector per text")
    rows = [list(map(float, vector)) for vector in vectors]
    dimension = len(rows[0]) if rows else 0
    if any(len(row) != dimension for row in rows):
        raise ValueError("Embedding vectors must have the same dimension")
    return rows


def _cosine(left, right):
    if not left or not right:
        return 0.0
    if len(left) != len(right):
        raise ValueError("Embedding vectors must have the same dimension")
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


def _ensure_vectors(chunks, embed, store=None, embedding_name=None, persist=False):
    if embed is None:
        return None
    if store is not None and embedding_name:
        vectors = [None] * len(chunks)
        cached_indices = [index for index, chunk in enumerate(chunks) if chunk.cached]
        if cached_indices:
            stored = store.get_vectors([chunks[index] for index in cached_indices], embedding_name)
            for index, vector in zip(cached_indices, stored, strict=True):
                vectors[index] = vector
        missing = [index for index, vector in enumerate(vectors) if vector is None]
        if missing:
            computed = _embed(embed, [chunks[index].text for index in missing])
            for index, vector in zip(missing, computed, strict=True):
                vectors[index] = vector
            if persist:
                store.put_vectors([chunks[index] for index in missing], embedding_name, computed)
        return vectors
    return _embed(embed, [chunk.text for chunk in chunks])


def _vector_scores(embed, query, chunks, store=None, embedding_name=None, persist=False):
    if embed is None:
        return None
    if not chunks:
        return []
    vectors = _ensure_vectors(chunks, embed, store, embedding_name, persist)
    query_vector = _embed(embed, [query])[0]
    return [_cosine(query_vector, vector) for vector in vectors]


def _matched_lines(chunk, query_terms):
    if not query_terms:
        return []
    lines = chunk.text.splitlines()
    matched = []
    for offset, line in enumerate(lines):
        lowered = line.casefold()
        if any(term in lowered for term in query_terms):
            matched.append({"line": chunk.start_line + offset, "text": line[:300]})
            if len(matched) == 20:
                break
    return matched


def search_chunks(chunks, query, embed, store=None, embedding_name=None):
    retrieval = _Retrieval(chunks)
    query_terms = tokens(query)
    lexical = retrieval.bm25(query_terms)
    vector = _vector_scores(embed, query, chunks, store, embedding_name)
    best_lexical = max(lexical, default=0.0)
    hits = []
    for index, chunk in enumerate(chunks):
        raw = lexical[index]
        similarity = vector[index] if vector is not None else None
        if vector is not None:
            normalized = raw / best_lexical if best_lexical else 0.0
            score = 0.7 * normalized + 0.3 * max(0.0, similarity)
        else:
            score = raw
        if score <= 0:
            continue
        hits.append(
            {
                "path": chunk.path,
                "chunk": chunk.index,
                "score": round(score, 6),
                "bm25": round(raw, 6),
                "vector": round(similarity, 6) if similarity is not None else None,
                "offset": chunk.start,
                "start_line": chunk.start_line,
                "end_line": chunk.end_line,
                "page": chunk.page,
                "matched_lines": _matched_lines(chunk, query_terms),
                "text": chunk.text,
            }
        )
    hits.sort(key=lambda item: (-item["score"], -item["bm25"], item["path"], item["chunk"]))
    return hits[:_RESULT_LIMIT]


def inspect_index(chunks):
    retrieval = _Retrieval(chunks)
    postings = defaultdict(list)
    for chunk, counts in zip(chunks, retrieval.terms, strict=True):
        for term, tf in counts.items():
            postings[term].append(
                {
                    "path": chunk.path,
                    "chunk": chunk.index,
                    "page": chunk.page,
                    "start_line": chunk.start_line,
                    "tf": tf,
                }
            )
    ranked = sorted(postings, key=lambda term: (-sum(item["tf"] for item in postings[term]), term))
    selected = ranked[:_TERM_LIMIT]
    documents = []
    for chunk in chunks:
        if documents and documents[-1]["path"] == chunk.path:
            documents[-1]["chunks"] += 1
        else:
            documents.append({"path": chunk.path, "chunks": 1})
    return {
        "documents": documents,
        "chunks": len(chunks),
        "terms": len(postings),
        "postings": {term: postings[term][:100] for term in selected},
        "truncated": len(postings) > _TERM_LIMIT,
    }


def similar(paths, reader, embed, store=None):
    if len(paths) != 2:
        raise ValueError("Expected two documents")
    chunks = _load_chunks(paths, reader, store)
    texts = ["\n".join(chunk.text for chunk in chunks if chunk.path == path) for path in paths]
    left = set(tokens(texts[0]))
    right = set(tokens(texts[1]))
    union = left | right
    result = {
        "jaccard": len(left & right) / len(union) if union else 0.0,
        "shared_terms": len(left & right),
        "cosine": None,
    }
    if embed is not None:
        vectors = _embed(embed, texts)
        result["cosine"] = _cosine(vectors[0], vectors[1])
    return result


def chunk(path, reader, store=None):
    return [
        {
            "path": item.path,
            "index": item.index,
            "offset": item.start,
            "end": item.end,
            "text": item.text,
            "start_line": item.start_line,
            "end_line": item.end_line,
            "page": item.page,
        }
        for item in _load_chunks([path], reader, store)
    ]


def _analyze(op, a, paths, reader, embed, embedding_name, store):
    if op == "chunk":
        if len(paths) != 1:
            raise ValueError("Expected one filename")
        return chunk(paths[0], reader, store)
    if op == "similar":
        return similar(paths, reader, embed, store)
    if op == "index":
        chunks = _load_chunks(paths, reader, store, persist=True)
        if embed is not None and store is not None:
            _ensure_vectors(chunks, embed, store, embedding_name, persist=True)
        return inspect_index(chunks)
    if op == "search":
        query = a["query"]
        if not isinstance(query, str) or not 1 <= len(query) <= 1000:
            raise ValueError("Expected query of 1-1000 characters")
        chunks = _load_chunks(paths, reader, store)
        return search_chunks(chunks, query, embed, store, embedding_name)
    raise ValueError


def analyze(op, a, paths, reader, embed=None, embedding_name=None, knowledge_index=None):
    context = _KnowledgeStore(knowledge_index) if knowledge_index else nullcontext(None)
    with context as store:
        return _analyze(op, a, paths, reader, embed, embedding_name, store)
