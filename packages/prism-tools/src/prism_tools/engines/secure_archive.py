"""Compatibility alias for :mod:`prism_tools.engines.local.secure_archive`."""

import sys as _sys

from prism_tools.engines.local import secure_archive as _impl

_sys.modules[__name__] = _impl
