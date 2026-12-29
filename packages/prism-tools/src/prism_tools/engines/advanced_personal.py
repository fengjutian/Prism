"""Compatibility alias for :mod:`prism_tools.engines.advanced.advanced_personal`."""

import sys as _sys

from prism_tools.engines.advanced import advanced_personal as _impl

_sys.modules[__name__] = _impl
