"""Compatibility alias for :mod:`app.services.tooling.office.advanced.advanced_office`."""

import sys as _sys

from app.services.tooling.office.advanced import advanced_office as _impl

_sys.modules[__name__] = _impl
