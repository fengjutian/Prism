"""Compatibility alias for :mod:`app.services.tooling.office.local.local_catalog`."""

import sys as _sys

from app.services.tooling.office.local import local_catalog as _impl

_sys.modules[__name__] = _impl
