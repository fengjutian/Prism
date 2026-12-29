"""Compatibility alias for :mod:`prism_tools.engines.local.local_visual`."""

import sys as _sys

from prism_tools.engines.local import local_visual as _impl

_sys.modules[__name__] = _impl
