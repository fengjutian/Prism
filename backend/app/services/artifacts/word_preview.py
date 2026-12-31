"""Cache pre-watermark PDFs in this process only. Call after authorization."""

from __future__ import annotations

import atexit
import hashlib
import os
import subprocess
import tempfile
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import Future
from pathlib import Path

from prism_tools.engines.advanced.advanced_office import _office_pdf

_lock = threading.Lock()
_cache = OrderedDict()
_pending = {}
_MAX_BYTES = 64 * 1024**2
_TTL = 300


class OfficeWorker:
    """One private profile per active principal. Busy workers fall back to isolated CLI."""

    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.profile = None
        self.owner = None
        self.timer = None
        self.jobs = 0

    def _stop(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        process, self.process = self.process, None
        if process and process.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    timeout=5,
                )
            else:
                process.terminate()
            process.wait(timeout=5)
        if self.profile:
            self.profile.cleanup()
            self.profile = None

    def close(self):
        with self.lock:
            self._stop()

    def _expire(self):
        with self.lock:
            if self.timer is threading.current_thread():
                self._stop()

    def convert(self, owner, program, source):
        python = Path(program).resolve().with_name("python.exe" if os.name == "nt" else "python")
        if not python.is_file() or not self.lock.acquire(blocking=False):
            return False
        try:
            if self.process is None or self.process.poll() is not None or self.owner != owner or self.jobs >= 32:
                self._stop()
                self.profile = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
                self.pipe = "prism_" + uuid.uuid4().hex
                self.owner = owner
                self.jobs = 0
                self.process = subprocess.Popen(
                    [
                        program,
                        "-env:UserInstallation=" + Path(self.profile.name).as_uri(),
                        "--headless",
                        "--norestore",
                        "--nodefault",
                        "--nofirststartwizard",
                        f"--accept=pipe,name={self.pipe};urp;StarOffice.ComponentContext",
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            subprocess.run(
                [str(python), str(Path(__file__).with_name("word_uno_client.py")), self.pipe, str(source)],
                check=True,
                timeout=35,
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            self.jobs += 1
            if self.timer:
                self.timer.cancel()
            self.timer = threading.Timer(120, self._expire)
            self.timer.daemon = True
            self.timer.start()
            return True
        except (OSError, subprocess.SubprocessError) as exc:
            self._stop()
            source.with_suffix(".pdf").unlink(missing_ok=True)
            if isinstance(exc, subprocess.TimeoutExpired):
                raise
            return False
        finally:
            self.lock.release()


_worker = OfficeWorker()
atexit.register(_worker.close)


def preview_pdf_bytes(owner, artifact_id, body: bytes) -> bytes:
    key = (owner, artifact_id, hashlib.sha256(body).digest())
    with _lock:
        now = time.monotonic()
        for expired in [k for k, (until, _) in _cache.items() if until <= now]:
            del _cache[expired]
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key][1]
        future = _pending.get(key)
        leader = future is None
        if leader:
            future = _pending[key] = Future()
    if not leader:
        return future.result(timeout=45)
    try:
        _, pdf = _office_pdf(
            ".docx", body, word_converter=lambda program, source: _worker.convert(owner, program, source)
        )
        if not pdf.startswith(b"%PDF-"):
            raise ValueError
        with _lock:
            _cache[key] = (time.monotonic() + _TTL, pdf)
            while len(_cache) > 32 or sum(len(v[1]) for v in _cache.values()) > _MAX_BYTES:
                _cache.popitem(last=False)
        future.set_result(pdf)
        return pdf
    except BaseException as exc:
        future.set_exception(exc)
        raise
    finally:
        with _lock:
            del _pending[key]
