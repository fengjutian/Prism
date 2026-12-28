import xml.etree.ElementTree as ET
from copy import deepcopy

import pytest

from app.evals.runtime_gate import MANIFEST, verify


@pytest.mark.parametrize("fault", ["missing", "duplicate", "replacement", "failure", "skipped", "error"])
def test_gate_requires_each_manifest_case_once(fault):
    ids = MANIFEST.read_text(encoding="utf-8").splitlines()
    root = ET.Element("testsuite")
    for node in ids:
        path, name = node.split("::", 1)
        ET.SubElement(root, "testcase", classname=path.removesuffix(".py").replace("/", "."), name=name)
    assert str(len(ids)) in verify(ids, root)[0]
    if fault == "missing":
        root.remove(root[0])
    elif fault == "duplicate":
        root.append(deepcopy(root[0]))
    elif fault == "replacement":
        root[0].set("name", "different_test")
    else:
        ET.SubElement(root[0], fault)
    with pytest.raises(ValueError):
        verify(ids, root)


def test_gate_rejects_invalid_manifest():
    ids = MANIFEST.read_text(encoding="utf-8").splitlines()
    for invalid in [[], ids[:59], ids + ids[:1]]:
        with pytest.raises(ValueError, match="unique"):
            verify(invalid, ET.Element("testsuite"))
