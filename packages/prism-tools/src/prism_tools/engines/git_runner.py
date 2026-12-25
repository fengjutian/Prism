"""Read-only commands for a repository explicitly selected by the embedding application."""

import os
import subprocess
import threading


def ensure_repo(target):
    if not (target / ".git").is_dir():
        raise ValueError("Expected the root of a trusted Git checkout")


def _run_git(target, args, *, timeout=15, max_bytes=524288, read_query=True):
    if not read_query:
        raise ValueError
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_LAZY_FETCH="1",
    )
    cmd = ["git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "protocol.allow=never", *args]
    with subprocess.Popen(
        cmd,
        cwd=target,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as child:
        timer = threading.Timer(timeout, child.kill)
        timer.start()
        try:
            data = child.stdout.read(max_bytes)
            if len(data) == max_bytes:
                child.kill()
            elif child.wait() != 0:
                raise ValueError("Git query failed or timed out")
            return 0, data, b""
        finally:
            timer.cancel()
