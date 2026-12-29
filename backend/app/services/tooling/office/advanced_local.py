"""Compatibility alias for :mod:`app.services.tooling.office.advanced.advanced_local`."""

import sys as _sys

from app.services.tooling.office.advanced import advanced_local as _impl

_sys.modules[__name__] = _impl
