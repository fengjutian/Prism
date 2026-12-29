"""Compatibility alias for :mod:`prism_tools.engines.deck.slide_design`."""

import sys as _sys

from prism_tools.engines.deck import slide_design as _impl

_sys.modules[__name__] = _impl
