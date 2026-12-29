"""Compatibility alias for :mod:`app.services.tooling.office.deck.deck_studio`."""

import sys as _sys

from app.services.tooling.office.deck import deck_studio as _impl

_sys.modules[__name__] = _impl
