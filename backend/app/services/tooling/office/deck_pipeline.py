"""Compatibility alias for :mod:`app.services.tooling.office.deck.deck_pipeline`."""

import sys as _sys

from app.services.tooling.office.deck import deck_pipeline as _impl

_sys.modules[__name__] = _impl
