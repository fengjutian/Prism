import hashlib
from types import SimpleNamespace as Obj

from app.services.agents.delivery import task_review as review


def test_classify_and_route():
    assert review.profile("你好")["complexity"] == "simple"
    assert review.profile("搜索资料，然后生成报告") == {"intent": "research", "complexity": "complex", "steps": 2}


def test_use_only_available_tools_and_matching_history():
    class DB:
        def execute(self, _):
            return Obj(
                all=lambda: [
                    ("succeeded", {"intent": "code", "successful": ["test", "secret"]}),
                    ("failed", {"intent": "code", "tool": "shell"}),
                    ("succeeded", {"intent": "document", "successful": ["shell"]}),
                ]
            )

    run = Obj(key_id="mine", id="r", agent_id="a")
    assert review.experience(DB(), run, "code", ["test", "shell"]) == {"preferred": ["test"], "caution": ["shell"]}
    run.key_id = None
    assert not review.experience(DB(), run, "code", ["test"])


def test_integrity(tmp_path, monkeypatch):
    path = tmp_path / "doc.txt"
    monkeypatch.setattr(review, "stored_path", lambda _: path)
    item = Obj(size_bytes=3, sha256=hashlib.sha256(b"abc").hexdigest())
    assert review.inspect_file(item) == "missing"
    for data, status in [(b"", "empty"), (b"x", "size_mismatch"), (b"abc", "verified"), (b"xyz", "hash_mismatch")]:
        path.write_bytes(data)
        assert review.inspect_file(item) == status


def test_nonzero_exit_replans_and_rejects_success_claim():
    events = []
    ctx = Obj(turn=1, data={})
    recorder = Obj(event=lambda name, **kwargs: events.append(name))
    call = Obj(name="shell.exec")
    result = Obj(status="succeeded", result={"exit_code": 1}, error_code=None)
    review.observe(ctx, call, result, recorder)
    assert events == ["task.replan", "task.validation"]
    assert review.reflect("全部完成", ctx.data)
    assert not review.reflect("未能全部完成", ctx.data)
    result.result = {"exit_code": 0}
    review.observe(ctx, call, result, recorder)
    assert not review.reflect("全部完成", ctx.data)
