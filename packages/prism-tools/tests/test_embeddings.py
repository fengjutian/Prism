import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from prism_tools import ToolRegistry
from prism_tools.embeddings import EmbeddingConfig, RemoteEmbedding


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return json.dumps(self._payload).encode()


class EmbeddingTests(unittest.TestCase):
    def test_config_from_env(self):
        config = EmbeddingConfig.from_env(
            {
                "PRISM_TOOLS_EMBEDDING_BASE_URL": "https://api.example.test/v1",
                "PRISM_TOOLS_EMBEDDING_API_KEY": "secret",
                "PRISM_TOOLS_EMBEDDING_MODEL": "embedding-model",
                "PRISM_TOOLS_EMBEDDING_DIMENSION": "3",
                "PRISM_TOOLS_EMBEDDING_BATCH_SIZE": "8",
                "PRISM_TOOLS_EMBEDDING_TIMEOUT_SECONDS": "15",
            }
        )
        self.assertEqual(
            (config.base_url, config.model, config.dimension, config.batch_size, config.timeout_seconds),
            ("https://api.example.test/v1", "embedding-model", 3, 8, 15.0),
        )
        self.assertIsNone(EmbeddingConfig.from_env({}))

    def test_config_alias(self):
        config = EmbeddingConfig.from_env(
            {
                "KNOWLEDGE_REMOTE_EMBEDDING_BASE_URL": "https://api.example.test/v1",
                "KNOWLEDGE_REMOTE_EMBEDDING_API_KEY": "secret",
                "KNOWLEDGE_REMOTE_EMBEDDING_MODEL": "embedding-model",
                "KNOWLEDGE_REMOTE_EMBEDDING_DIMENSION": "3",
            }
        )
        self.assertEqual(config.model, "embedding-model")

    def test_remote_embedding(self):
        remote = RemoteEmbedding(
            EmbeddingConfig(
                base_url="https://api.example.test/v1",
                api_key="secret",
                model="embedding-model",
                dimension=2,
            )
        )
        self.assertTrue(remote.name.startswith("remote:"))
        payload = {
            "data": [
                {"index": 1, "embedding": [0.0, 2.0]},
                {"index": 0, "embedding": [3.0, 4.0]},
            ]
        }
        with patch("prism_tools.embeddings.urlopen", return_value=FakeResponse(payload)) as opened:
            vectors = remote.embed(["a", "b"])
        self.assertEqual(vectors, [[0.6, 0.8], [0.0, 1.0]])
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.example.test/v1/embeddings")
        self.assertIn('"model": "embedding-model"', request.data.decode())

    def test_retries_transient_failure(self):
        remote = RemoteEmbedding(
            EmbeddingConfig(
                base_url="https://api.example.test/v1",
                api_key="secret",
                model="embedding-model",
                dimension=2,
                max_retries=1,
                retry_backoff_seconds=0.25,
            )
        )
        payload = {"data": [{"index": 0, "embedding": [1.0, 0.0]}]}
        with (
            patch(
                "prism_tools.embeddings.urlopen",
                side_effect=[URLError("temporary"), FakeResponse(payload)],
            ) as opened,
            patch("prism_tools.embeddings.time.sleep") as sleep,
        ):
            self.assertEqual(remote.embed(["a"]), [[1.0, 0.0]])
        self.assertEqual(opened.call_count, 2)
        sleep.assert_called_once_with(0.25)

    def test_rejects_insecure_endpoint(self):
        with self.assertRaises(ValueError):
            RemoteEmbedding(
                EmbeddingConfig(
                    base_url="http://api.example.test/v1",
                    api_key="secret",
                    model="embedding-model",
                    dimension=2,
                )
            )

    def test_registry_from_env(self):
        env = {
            "PRISM_TOOLS_EMBEDDING_BASE_URL": "https://api.example.test/v1",
            "PRISM_TOOLS_EMBEDDING_API_KEY": "secret",
            "PRISM_TOOLS_EMBEDDING_MODEL": "embedding-model",
            "PRISM_TOOLS_EMBEDDING_DIMENSION": "2",
        }
        with patch.dict("os.environ", env, clear=True):
            registry = ToolRegistry.from_env(knowledge_index=":memory:")
        self.assertTrue(registry._embedding_name.startswith("remote:"))


class KnowledgePersistenceTests(unittest.TestCase):
    def test_persistent_index_reuses_chunks_and_vectors(self):
        with tempfile.TemporaryDirectory() as folder:
            index = str(Path(folder) / "knowledge.sqlite3")
            calls = []

            def embed(texts):
                calls.append(list(texts))
                return [[1.0, 0.0] if "alpha" in text else [0.0, 1.0] for text in texts]

            files = {"a": b"alpha one", "b": b"beta two"}
            registry = ToolRegistry(
                embed=embed,
                embedding_name="test-embedding",
                knowledge_index=index,
            )
            registry.execute("knowledge.index", {"paths": ["a", "b"]}, read_bytes=files.__getitem__)
            self.assertEqual(len(calls), 1)
            self.assertEqual(sorted(calls[0]), ["alpha one", "beta two"])

            calls.clear()
            reopened = ToolRegistry(
                embed=embed,
                embedding_name="test-embedding",
                knowledge_index=index,
            )
            hits = reopened.execute(
                "knowledge.search",
                {"paths": ["a", "b"], "query": "alpha"},
                read_bytes=files.__getitem__,
            )
            self.assertEqual(hits[0]["path"], "a")
            self.assertGreater(hits[0]["vector"], 0)
            self.assertEqual(calls, [["alpha"]])

    def test_persistent_index_without_embedding(self):
        with tempfile.TemporaryDirectory() as folder:
            index = str(Path(folder) / "knowledge.sqlite3")
            files = {"a": b"alpha one", "b": b"beta two"}
            ToolRegistry(knowledge_index=index).execute(
                "knowledge.index", {"paths": ["a", "b"]}, read_bytes=files.__getitem__
            )
            hits = ToolRegistry(knowledge_index=index).execute(
                "knowledge.search", {"paths": ["a", "b"], "query": "beta"}, read_bytes=files.__getitem__
            )
            self.assertEqual(hits[0]["path"], "b")
            self.assertIsNone(hits[0]["vector"])
