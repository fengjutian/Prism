"""Compatibility alias for :mod:`prism_tools.engines.advanced.advanced_local`."""

import sys as _sys

from prism_tools.engines.advanced import advanced_local as _impl

_sys.modules[__name__] = _impl
