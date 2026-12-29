"""Compatibility alias for :mod:`prism_tools.engines.advanced.advanced_office`."""

import sys as _sys

from prism_tools.engines.advanced import advanced_office as _impl

_sys.modules[__name__] = _impl
