"""Compatibility alias for :mod:`prism_tools.engines.shared.base`."""

import sys as _sys

from prism_tools.engines.shared import base as _impl

_sys.modules[__name__] = _impl
