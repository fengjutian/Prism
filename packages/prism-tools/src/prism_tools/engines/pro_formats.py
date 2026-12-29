"""Compatibility alias for :mod:`prism_tools.engines.pro.pro_formats`."""

import sys as _sys

from prism_tools.engines.pro import pro_formats as _impl

_sys.modules[__name__] = _impl
