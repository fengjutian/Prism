"""Compatibility alias for :mod:`prism_tools.engines.shared.recognition`."""

import sys as _sys

from prism_tools.engines.shared import recognition as _impl

_sys.modules[__name__] = _impl
