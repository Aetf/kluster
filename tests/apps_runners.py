"""What `test_apps_runners.py` declares the application with, and `declared()`, which the run of every application calls (`test_apps_placement.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from kluster.components.apps.runners import Runners
from kluster.conventions.sealed import RUNNER_REGISTRATION
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ChartPin, ImagePin
from putils import Component

IMAGE = ImagePin('registry.example.invalid/actions-runner', '9.9.9', f'sha256:{"4" * 64}')
CHART = ChartPin(
    name='gha-runner-scale-set',
    repository='oci://registry.example.invalid/charts',
    version='9.9.9',
    digest=f'sha256:{"5" * 64}',
    definitions=False,
)


def declared() -> Sequence[Component]:
    """The runners, for the run that declares every application component (`test_apps_placement.py`)."""
    return (
        Runners(
            'runners',
            chart=CHART,
            image=IMAGE,
            registration=Ciphertext(RUNNER_REGISTRATION, dict.fromkeys(RUNNER_REGISTRATION.keys, 'AgB-sealed')),
        ),
    )
