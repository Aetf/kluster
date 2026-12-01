"""A retired provider class that state still names.

An instance's first-run setup is part of `AdGuardConfiguration`'s converge
(`configuration`).
"""

from __future__ import annotations

import pulumi.dynamic as dynamic

__all__ = ('AdGuardSetupProvider',)


class AdGuardSetupProvider(dynamic.ResourceProvider):
    """Retired, and does nothing.

    State written before `AdGuardConfiguration` holds resources whose
    `__provider` names this class, and the engine unpickles it to delete them.
    It goes, with this module, once no stack's state names it.
    """
