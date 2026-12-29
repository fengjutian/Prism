"""Compatibility alias for :mod:`prism_tools.engines.pro.pro_local`."""

import sys as _sys

from prism_tools.engines.pro import pro_local as _impl

_sys.modules[__name__] = _impl
