import unittest
from unittest.mock import Mock

from prism_tools import ToolRegistry
from prism_tools.host_catalog import TOOLS as HOST_TOOLS
from prism_tools.metadata import ACCESS_KITS, KIT_SIZES


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()

    def test_memberships(self):
        self.assertEqual(len(self.registry.list()), 696)
        self.assertEqual(len(KIT_SIZES), 67)
        for kit, size in KIT_SIZES.items():
            self.assertEqual(len(self.registry.list(kit=kit)), size)
        self.assertEqual(ACCESS_KITS["local_directory.edit"], {"files": 15, "website": 39})
        self.assertIsNone(self.registry.describe("shell.environment").read_only)
        for name, (description, fields, read_only, category) in HOST_TOOLS.items():
            tool = self.registry.describe(name)
            self.assertEqual(tool.description, description)
            self.assertEqual(tool.arguments, tuple(fields.split()))
            self.assertEqual(tool.read_only, read_only)
            self.assertEqual(tool.category, category)
            self.assertEqual(tool.kits, ())
            self.assertFalse(tool.portable)

    def test_search(self):
        self.assertEqual(self.registry.search("git.status")[0].name, "git.status")
        self.assertEqual(self.registry.search("unzip")[0].name, "zip.extract")
        self.assertEqual(self.registry.search("unzip", kit="git"), [])
        self.assertEqual(len(self.registry.list(category="archives", kit="website")), 1)

    def test_restricted_catalog(self):
        restricted = ToolRegistry(allowed={"file.checksum"})
        self.assertEqual(restricted.search("git.status"), [])
        self.assertEqual(ToolRegistry(allowed=[]).list(), [])
        reader = Mock()
        with self.assertRaises(KeyError):
            restricted.execute("file.compare", {"paths": ["a", "b"]}, read_bytes=reader)
        with self.assertRaises(NotImplementedError):
            self.registry.execute("shell.build", {}, read_bytes=reader)
        with self.assertRaises(ValueError):
            self.registry.execute("file.compare", {"paths": ["a"]}, read_bytes=reader)
        reader.assert_not_called()

    def test_file_operations(self):
        reader = {"a": b"abc", "b": b"abd", "c": b"abc"}.__getitem__
        run = self.registry.execute
        result = run("file.checksum", {"path": "a"}, read_bytes=reader)
        self.assertEqual(result["sha256"], "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        diff = run("file.compare", {"paths": ["a", "b"]}, read_bytes=reader)
        self.assertEqual(diff["first_difference"], 2)
        groups = run("file.duplicates", {"files": ["a", "b", "c"]}, read_bytes=reader)
        self.assertEqual(groups["groups"], [["a", "c"]])
        with self.assertRaises(PermissionError):
            run("file.checksum", {"path": "a"}, read_bytes=Mock(side_effect=PermissionError))
