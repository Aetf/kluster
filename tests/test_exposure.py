"""The pieces of `kluster.components.apps.exposure` that no application's suite reaches on its own.

What `expose` emits for an application is held by `tests/test_apps.py`, and
what the portal's component declares by `tests/test_apps_authelia.py`. Here is
what those leave: a refusal that no correct declaration reaches.
"""

from __future__ import annotations

import pytest

from kluster.components.apps.exposure import PORTAL, check_allow


def test_the_checks_allow_for_no_pods_named_is_refused() -> None:
    """An empty selector picks every pod in the portal's namespace, and the allow would open them all to every node."""
    with pytest.raises(ValueError, match='need the pods that serve the portal'):
        _ = check_allow('portal-checks', PORTAL, selector={})
