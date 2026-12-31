"""The credential file layer, closed for the whole test process, and the blocks that open it.

The acquisition chain's second layer (`kluster.lib.acquisition`) is a file in
the checkout's `.credentials/`, and on an operator's workstation the checkout
a test process runs from holds the operator's own: the account roots, the
operator passphrase, the client bundle. `close` shuts that layer for the
process, before any test module is collected, by replacing the one function
that forms a checkout's `.credentials/`, `kluster.lib.workstation.slots`, and
by removing the variables that carry a path to credential material.
`tests/conftest.py` calls it from `pytest_configure`, and undoes it from
`pytest_unconfigure` (framework/testing.md §1.1).

The replacement is keyed on location. Asked for the checkout the process runs
from, it answers `CLOSED`, a directory below a device file: every slot in it is
absent, and the operating system creates nothing there, for root as for
anyone. Asked for any other checkout -- one a case built under its `tmp_path`
-- it answers that checkout's own, because that layer is the case's.

A case that needs the running checkout's layer opens a block of its own over
the closed one, `opened`, on a directory the case owns. The drills, which read
and rotate the operator's kit, open no layer: `live` hands back the one
variable that names the kit. A named module rather than part of `conftest`,
because test modules import from it and `conftest` is not a name an import can
aim at -- the reason `memory_keyring` is one.

The two slots outside the checkout, the workstation's kubeconfig and its
talosconfig, are closed the same way: `kluster.lib.workstation.kubeconfig` and
`talosconfig` are replaced, and asked while the environment still names the
operator's file each answers a path below the same device file,
`KUBECONFIG_CLOSED` and `TALOSCONFIG_CLOSED`. A case that points the
environment at a directory of its own is answered there, because that file is
the case's: `HOME` for the talosconfig, and for the kubeconfig
`XDG_CONFIG_HOME`, or `HOME` where that variable is unset. `live` leaves both
closed: no drill reads them.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import root_credentials

from kluster.lib import workstation
from kluster.scripts.credentials import kdbx

if TYPE_CHECKING:
    from collections.abc import Generator

#: The production function, captured before anything replaces it: what every
#: checkout other than the running one is answered with, and what `live`
#: opens the running one's real layer through.
_SLOTS = workstation.slots
_KUBECONFIG = workstation.kubeconfig
_TALOSCONFIG = workstation.talosconfig

#: The running checkout's `.credentials/` while the layer is closed: below a
#: device file, so every slot is absent and nothing can be created, and a
#: refusal names a path that says why. Formed by the captured function, so it
#: is the same path whether or not the closure is installed yet.
CLOSED = _SLOTS(Path(os.devnull))

#: The workstation's kubeconfig and talosconfig while the layer is closed,
#: below the same device file: absent to every reader, and created by no writer.
KUBECONFIG_CLOSED = Path(os.devnull) / workstation.KUBECONFIG
TALOSCONFIG_CLOSED = Path(os.devnull) / workstation.TALOSCONFIG


@dataclass
class _Layer:
    """What `close` found, and the blocks opened over it since, innermost last."""

    #: The checkout the process runs from, resolved; `None` while not closed.
    running: Path | None = None
    #: The kit's path variable as the process received it, for `live` to hand back.
    kit: str | None = None
    #: The workstation's two client files as the process received its environment.
    kubeconfig: Path | None = None
    talosconfig: Path | None = None
    opened: list[Path] = field(default_factory=list)


_LAYER = _Layer()


def _slots(checkout: Path) -> Path:
    """`workstation.slots` while the layer is closed: the running checkout's is the innermost block's, else `CLOSED`."""
    if checkout.resolve() != _LAYER.running:
        return _SLOTS(checkout)
    return _LAYER.opened[-1] if _LAYER.opened else CLOSED


def _kubeconfig() -> Path:
    """`workstation.kubeconfig` while the layer is closed: `KUBECONFIG_CLOSED` where it would be the operator's file."""
    answer = _KUBECONFIG()
    return KUBECONFIG_CLOSED if answer == _LAYER.kubeconfig else answer


def _talosconfig() -> Path:
    """`workstation.talosconfig` while the layer is closed: `TALOSCONFIG_CLOSED` where it would be the operator's file."""
    answer = _TALOSCONFIG()
    return TALOSCONFIG_CLOSED if answer == _LAYER.talosconfig else answer


def close(patch: pytest.MonkeyPatch) -> None:
    """Close the running checkout's file layer through `patch`, whose `undo` opens it again.

    The running checkout is resolved here, once, the way `directory()`
    resolves it. The variables removed are `root_credentials.UNMASKED_PATHS`:
    left unmasked as values, because a path discloses nothing, they are still
    the way a process a case starts would follow its way to that material.
    The workstation's kubeconfig and talosconfig are resolved here too, under
    the environment the process received, which is what makes them the
    operator's.
    """
    _LAYER.running = workstation.repo_root().resolve()
    _LAYER.kubeconfig = _KUBECONFIG()
    _LAYER.talosconfig = _TALOSCONFIG()
    _LAYER.kit = os.environ.get(kdbx.PATH_ENV)
    _LAYER.opened.clear()
    patch.setattr(workstation, 'slots', _slots)
    patch.setattr(workstation, 'kubeconfig', _kubeconfig)
    patch.setattr(workstation, 'talosconfig', _talosconfig)
    for name in root_credentials.UNMASKED_PATHS:
        patch.delenv(name, raising=False)


@contextmanager
def opened(directory: Path) -> Generator[Path]:
    """`directory` as the running checkout's `.credentials/` for the block, for every reader.

    Not created by opening it, as `directory()` creates nothing. Blocks end
    innermost first, and the end of one puts back what the enclosing block
    opened -- the closed layer outside every block -- without resolving
    anything, which is the discipline `memory_keyring.installed` keeps.
    """
    _LAYER.opened.append(directory)
    try:
        yield directory
    finally:
        ended = _LAYER.opened.pop()
        assert ended is directory, 'a file layer block ended out of order'


@contextmanager
def live() -> Generator[None]:
    """`$KLUSTER_KDBX` as the process received it, for the block; the layer stays closed.

    For `tests/live/` alone: a drill opens and rotates the operator's kit,
    at the path that variable names, and is collected only on the
    operator's say-so (`RUN_LIVE_DRILLS`). The kit is the one credential a
    drill reads, so the variable naming it is all this hands back: the
    checkout's `.credentials/` and the other path variables stay closed.
    """
    assert _LAYER.running is not None, 'the file layer was never closed, so there is nothing to reopen'
    with pytest.MonkeyPatch.context() as patch:
        if _LAYER.kit is not None:
            patch.setenv(kdbx.PATH_ENV, _LAYER.kit)
        yield
