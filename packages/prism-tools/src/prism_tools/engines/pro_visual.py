"""Compatibility alias for :mod:`prism_tools.engines.pro.pro_visual`."""

import sys as _sys

from prism_tools.engines.pro import pro_visual as _impl

_sys.modules[__name__] = _impl
