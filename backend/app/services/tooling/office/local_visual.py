"""Compatibility alias for :mod:`app.services.tooling.office.local.local_visual`."""

import sys as _sys

from app.services.tooling.office.local import local_visual as _impl

_sys.modules[__name__] = _impl
