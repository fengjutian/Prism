"""Compatibility alias for :mod:`app.services.tooling.office.deck.deck_preview`."""

import sys as _sys

from app.services.tooling.office.deck import deck_preview as _impl

_sys.modules[__name__] = _impl
