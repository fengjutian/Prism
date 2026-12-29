"""Compatibility alias for :mod:`app.services.tooling.office.pro.pro_local`."""

import sys as _sys

from app.services.tooling.office.pro import pro_local as _impl

_sys.modules[__name__] = _impl
