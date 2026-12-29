"""Compatibility alias for :mod:`prism_tools.engines.local.local_data`."""

import sys as _sys

from prism_tools.engines.local import local_data as _impl

_sys.modules[__name__] = _impl
