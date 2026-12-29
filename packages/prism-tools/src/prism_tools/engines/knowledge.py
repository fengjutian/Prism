"""BM25 retrieval with source citations and optional host-provided vectors."""

from __future__ import annotations

import io
import math
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import PurePath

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
            part
            for part in (token.strip() for token in jieba.lcut(lowered))
            if part and _TOKEN_CHAR.search(part)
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


def _segment_chunks(path, text, page, start_index):
    line_starts = _line_starts(text)
    chunks = []
    for start, end in _split_spans(text):
        snippet = text[start:end]
        if not snippet.strip():
            continue
        chunks.append(
            _Chunk(
                path=path,
                index=start_index + len(chunks),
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


def _load_chunks(paths, reader):
    chunks = []
    text_bytes = 0
    pdf_bytes = 0
    text_chars = 0
    for path in paths:
        body = reader(path)
        if PurePath(path).suffix.lower() == ".pdf":
            pdf_bytes += len(body)
            if pdf_bytes > _MAX_PDF_BYTES:
                raise ValueError("PDF inputs exceed 8 MiB")
            segments = _pdf_segments(body)
        else:
            text_bytes += len(body)
            if text_bytes > _MAX_TEXT_BYTES:
                raise ValueError("Text inputs exceed 1 MiB")
            segments = _text_segments(body)
        for text, page in segments:
            text_chars += len(text)
            if text_chars > _MAX_TEXT_CHARS:
                raise ValueError("Extracted text exceeds 1 MiB")
            chunks.extend(_segment_chunks(path, text, page, len(chunks)))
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


def _vector_scores(embed, query, chunks):
    if embed is None:
        return None
    if not chunks:
        return []
    vectors = _embed(embed, [query, *(chunk.text for chunk in chunks)])
    query_vector, *chunk_vectors = vectors
    return [_cosine(query_vector, vector) for vector in chunk_vectors]


def search_chunks(chunks, query, embed):
    retrieval = _Retrieval(chunks)
    lexical = retrieval.bm25(tokens(query))
    vector = _vector_scores(embed, query, chunks)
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


def similar(paths, reader, embed):
    if len(paths) != 2:
        raise ValueError("Expected two documents")
    chunks = _load_chunks(paths, reader)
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


def chunk(path, reader):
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
        for item in _load_chunks([path], reader)
    ]


def analyze(op, a, paths, reader, embed=None):
    if op == "chunk":
        if len(paths) != 1:
            raise ValueError("Expected one filename")
        return chunk(paths[0], reader)
    if op == "similar":
        return similar(paths, reader, embed)
    if op == "index":
        return inspect_index(_load_chunks(paths, reader))
    if op == "search":
        query = a["query"]
        if not isinstance(query, str) or not 1 <= len(query) <= 1000:
            raise ValueError("Expected query of 1-1000 characters")
        return search_chunks(_load_chunks(paths, reader), query, embed)
    raise ValueError
