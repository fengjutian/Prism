"""Compatibility alias for :mod:`prism_tools.engines.shared.support`."""

import sys as _sys

from prism_tools.engines.shared import support as _impl

_sys.modules[__name__] = _impl
