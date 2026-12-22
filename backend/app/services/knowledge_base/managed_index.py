"""Versioned local retrieval workspace. One trusted SQLite file per tenant/base."""

import json
import sqlite3
from hashlib import sha256
from pathlib import Path

from .chunking import chunk_text_sections
from .embeddings import EmbeddingProvider, cosine
from .hybrid import bm25_scores, fuse_scores, positive_ranks
from .rerank import rerank_chunks


class ManagedIndex:
    def __init__(self, path: Path, tenant: str, base: str, *, existing: bool = False):
        if not tenant or not base:
            raise ValueError("Missing scope")
        if existing:
            self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)
            try:
                if self.db.execute("SELECT tenant,base FROM scope").fetchall() != [(tenant, base)]:
                    raise ValueError("Scope mismatch")
            except Exception:
                self.db.close()
                raise
            return
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS scope(id INTEGER PRIMARY KEY, tenant TEXT, base TEXT, active INTEGER);
            CREATE TABLE IF NOT EXISTS revisions(
              rev INTEGER PRIMARY KEY, doc TEXT, content TEXT, source TEXT, readers TEXT);
            CREATE INDEX IF NOT EXISTS history ON revisions(doc, rev);
            CREATE VIEW IF NOT EXISTS current_docs AS SELECT * FROM revisions
              WHERE rev IN (SELECT max(rev) FROM revisions GROUP BY doc);
            CREATE TABLE IF NOT EXISTS generations(
              generation INTEGER PRIMARY KEY, model TEXT, dimension INTEGER);
            CREATE TABLE IF NOT EXISTS members(generation INTEGER, rev INTEGER);
            CREATE TABLE IF NOT EXISTS vectors(
              model TEXT, dimension INTEGER, digest TEXT, data TEXT, PRIMARY KEY(model,dimension,digest));
            CREATE TABLE IF NOT EXISTS sync_state(doc TEXT PRIMARY KEY, body TEXT);
        """)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO scope VALUES(1,?,?,NULL)", (tenant, base))
        if self.db.execute("SELECT tenant,base FROM scope").fetchone() != (tenant, base):
            self.db.close()
            raise ValueError("Scope mismatch")

    def put(self, doc: str, content: str | None, source: str, readers: list[str] | None = None):
        """None content is a tombstone. None ACL inherits the base, [] denies all."""
        if (
            not doc
            or not source
            or (
                readers is not None
                and (not isinstance(readers, list) or not all(isinstance(r, str) and r for r in readers))
            )
        ):
            raise ValueError("Invalid document or ACL")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            return self._append(doc, content, source, json.dumps(readers))

    def _append(self, doc, content, source, acl):
        old = self.db.execute("SELECT * FROM current_docs WHERE doc=?", (doc,)).fetchone()
        if old and old[2:] == (content, source, acl):
            return old[0]
        return self.db.execute("INSERT INTO revisions VALUES(NULL,?,?,?,?)", (doc, content, source, acl)).lastrowid

    def sync_file(self, doc: str, path: Path):
        """Three-way merge of existing UTF-8 text files. Missing files never imply deletion."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            remote = path.read_text(encoding="utf8")
            row = self.db.execute("SELECT content,source,readers FROM current_docs WHERE doc=?", (doc,)).fetchone()
            prior = self.db.execute("SELECT body FROM sync_state WHERE doc=?", (doc,)).fetchone()
            source = path.resolve().as_uri()
            if row and (row[1] != source or row[0] is None):
                raise ValueError("Source mismatch or deleted document")
            result = "unchanged"
            if not row or remote != row[0]:
                if not row or (prior and prior[0] == row[0]):
                    self._append(doc, remote, source, row[2] if row else "null")
                    result = "pulled"
                elif prior and prior[0] == remote:
                    import tempfile

                    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                        tmp = Path(f.name)
                    try:
                        tmp.write_text(row[0], encoding="utf8")
                        if path.read_text(encoding="utf8") != remote:
                            raise ValueError("Concurrent file edit")
                        tmp.replace(path)
                    finally:
                        tmp.unlink(missing_ok=True)
                    remote = row[0]
                    result = "pushed"
                else:
                    raise ValueError("Conflicting revisions")
            self.db.execute("INSERT OR REPLACE INTO sync_state VALUES(?,?)", (doc, remote))
            return result

    def build(self, provider: EmbeddingProvider):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            key = (provider.name, provider.dimension)
            generation = self.db.execute("INSERT INTO generations VALUES(NULL,?,?)", key).lastrowid
            missing: dict[str, str] = {}
            for rev, body in self.db.execute("SELECT rev,content FROM current_docs WHERE content IS NOT NULL"):
                self.db.execute("INSERT INTO members VALUES(?,?)", (generation, rev))
                for _, text in chunk_text_sections(body):
                    digest = sha256(text.encode()).hexdigest()
                    if not self.db.execute(
                        "SELECT 1 FROM vectors WHERE model=? AND dimension=? AND digest=?", (*key, digest)
                    ).fetchone():
                        missing[digest] = text
            items = list(missing.items())
            for start in range(0, len(items), 32):
                batch = items[start : start + 32]
                vectors = provider.embed([text for _, text in batch])
                for (digest, _), vec in zip(batch, vectors, strict=True):
                    if len(vec) != provider.dimension:
                        raise ValueError("Unexpected embedding dimension")
                    self.db.execute(
                        "INSERT INTO vectors VALUES(?,?,?,?)", (*key, digest, json.dumps(vec, allow_nan=False))
                    )
            return generation

    def activate(self, generation: int):
        with self.db:
            if not self.db.execute(
                "UPDATE scope SET active=? WHERE EXISTS (SELECT 1 FROM generations WHERE generation=?)",
                (generation, generation),
            ).rowcount:
                raise ValueError("Unknown generation")

    def search(
        self,
        query: str,
        provider: EmbeddingProvider,
        *,
        principals: set[str],
        base_readers: set[str],
        limit: int = 5,
        rerank: bool = False,
    ):
        if limit < 1 or not principals.intersection(base_readers):
            return []
        with self.db:
            self.db.execute("BEGIN")
            active = self.db.execute("SELECT * FROM generations JOIN scope ON generation=active").fetchone()
            if not active or active[1:3] != (provider.name, provider.dimension):
                raise ValueError("Activate an index matching the embedding model")
            rows = self.db.execute(
                """
              SELECT r.doc,r.rev,r.content,r.source,r.readers,c.readers FROM members m
              JOIN revisions r ON r.rev=m.rev JOIN current_docs c ON r.doc=c.doc
              WHERE m.generation=? AND c.content IS NOT NULL ORDER BY r.doc""",
                (active[0],),
            )
            hits = []
            vectors = []
            for doc, rev, body, source, old, current in rows:
                if any(
                    acl is not None and not principals.intersection(acl)
                    for acl in (json.loads(old), json.loads(current))
                ):
                    continue
                for seq, (section, text) in enumerate(chunk_text_sections(body)):
                    digest = sha256(text.encode()).hexdigest()
                    data = self.db.execute(
                        "SELECT data FROM vectors WHERE model=? AND dimension=? AND digest=?",
                        (provider.name, provider.dimension, digest),
                    ).fetchone()[0]
                    vectors.append(json.loads(data))
                    hits.append(
                        {
                            "doc": doc,
                            "revision": rev,
                            "generation": active[0],
                            "source": source,
                            "section": section,
                            "seq": seq,
                            "text": text,
                            "sha256": digest,
                        }
                    )
        if not hits:
            return []
        q = provider.embed([query])[0]
        kw = bm25_scores(query, [h["text"] for h in hits])
        ranked = fuse_scores(kw, positive_ranks(kw), positive_ranks([cosine(q, v) for v in vectors]))
        candidates = [{**hits[i], "score": score} for i, score in ranked[: max(20, limit)]]
        if rerank and candidates:
            order = rerank_chunks(query, [h["text"] for h in candidates])
            if order is not None:
                candidates = [candidates[i] for i in order]
        return candidates[:limit]
