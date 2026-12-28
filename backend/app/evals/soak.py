"""Offline endurance test for the production harness. Requires psutil."""

import argparse
import asyncio
import gc
import json
import time
import tracemalloc
from pathlib import Path

import psutil
from prism_harness import LoopConfig, ModelDone, Reply, RunContext, ToolCall, ToolOutcome, run_loop

from app.evals.faults import Fault, FaultPlan


class Ports:
    def __init__(self, index: int) -> None:
        self.called = False
        rules = [Fault(target="tool", kind="timeout", attempt=1)] if index % 5 == 0 else []
        self.plan = FaultPlan(rules)

    async def stream(self, *, messages, tools):
        await asyncio.sleep(0)
        if self.called:
            yield ModelDone(Reply(text="done"))
        else:
            yield ModelDone(Reply(tool_calls=(ToolCall(id="r", name="read"),)))

    async def invoke(self, call, *, turn):
        self.called = True
        try:
            self.plan.hit("tool")
        except TimeoutError:
            return ToolOutcome(status="failed", error_code="tool_timeout")
        return ToolOutcome(status="ok", result={"value": 1})


async def cycle(index: int) -> None:
    ports = Ports(index)
    result = await run_loop(RunContext(run_id=str(index)), LoopConfig(model=ports, tools=ports))
    ports.plan.verify()
    if result.answer != "done" or result.tool_calls != 1:
        raise RuntimeError("Unexpected run result")


def sample(process: psutil.Process) -> dict[str, int]:
    gc.collect()
    return {
        "rss": process.memory_info().rss,
        "python_bytes": tracemalloc.get_traced_memory()[0],
        "handles": process.num_handles() if hasattr(process, "num_handles") else process.num_fds(),
        "threads": process.num_threads(),
        "tasks": len(asyncio.all_tasks()),
        "children": len(process.children()),
    }


LIMITS = {"rss": 64 << 20, "python_bytes": 8 << 20, "handles": 4, "threads": 2, "tasks": 0, "children": 0}


async def soak(seconds: float, output: Path) -> None:
    if not 0 < seconds <= 86400:
        raise ValueError("Duration must be positive and at most one day")
    process = psutil.Process()
    tracemalloc.start()
    count = 0
    next_sample = 0.0
    with output.open("w", encoding="utf-8") as report:
        for _ in range(10):
            await asyncio.gather(*(cycle(i) for i in range(5)))
            await asyncio.sleep(0.05)
        sample(process)
        baseline = sample(process)
        start = time.monotonic()
        while True:
            await asyncio.gather(*(cycle(count + i) for i in range(5)))
            count += 5
            await asyncio.sleep(0.05)
            elapsed = time.monotonic() - start
            if elapsed < next_sample and elapsed < seconds:
                continue
            current = sample(process)
            growth = {key: current[key] - baseline[key] for key in LIMITS}
            exceeded = [key for key, limit in LIMITS.items() if growth[key] > limit]
            row = {
                "seconds": round(elapsed, 3),
                "runs": count,
                "metrics": current,
                "growth": growth,
                "exceeded": exceeded,
            }
            print(json.dumps(row), file=report, flush=True)
            if exceeded:
                raise RuntimeError(f"Resource limits exceeded: {exceeded}")
            if elapsed >= seconds:
                print(json.dumps(row))
                return
            next_sample = elapsed + 10


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--output", type=Path, default=Path("soak.jsonl"))
    args = parser.parse_args()
    asyncio.run(soak(args.seconds, args.output))
