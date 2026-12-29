"""Compatibility alias for :mod:`app.services.tooling.office.local.secure_archive`."""

import sys as _sys

from app.services.tooling.office.local import secure_archive as _impl

_sys.modules[__name__] = _impl
