"""The control planes' etcd accepts the flags their machine configuration gives it.

Talos hands `cluster.etcd.extraArgs` to etcd as `--<flag>=<value>` when the
service starts (`Args`, `pkg/argsbuilder` at v1.13.9), and `talosctl
validate` does not read them, so a flag etcd refuses is found otherwise only
at a control plane's next boot. The flags here are read off the configuration
`talosctl gen config` renders from the component's patches, and etcd itself
judges them.

**The etcd is the one Talos runs**: the binary of the image in
`CONTROL_PLANE_PINS`, whose repository and tag `tests/test_apps_database.py`
holds to those the pinned Talos release names. It is read out of the image as
`image_busybox` has it, which runs where podman is on `PATH`.

**etcd is asked without starting a server.** It parses its flags, validates
them as a set, and only then reads its data directory, ahead of every
listener and every write (`startEtcdOrProxyV2`, `server/etcdmain/etcd.go` at
v3.6.12). So it is handed a regular file as its data directory: flags that
parse and pass that validation take it as far as that file, which it stops
at, and an unknown flag, a value of the wrong type or a set it refuses never
do. A value etcd reads only as it starts its server is not judged here: an
`auto-compaction-retention` that is no duration, a cipher suite it does not
know, a port past 65535.

What Talos adds of its own, its flags and `ETCD_CIPHER_SUITES` in the
environment, is not held here, nor is any conflict between that and these.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import image_busybox
import pinned_tools
import process_sessions
import pytest
import yaml
from control_plane import CONTROL_PLANE_PINS

from kluster import conventions
from kluster.components import talos

pytestmark = pytest.mark.images(CONTROL_PLANE_PINS['etcd'])

#: Where the etcd image keeps the binary, and Talos runs it from
#: (`internal/app/machined/pkg/system/services/etcd.go` at v1.13.9).
BINARY = '/usr/local/bin/etcd'

#: The bound on one `talosctl` or `etcd` call, each of which ends in under a
#: second: a stop-loss.
TIMEOUT = 12


def rendered_flags(cwd: Path) -> list[str]:
    """A control plane's `cluster.etcd.extraArgs`, as Talos renders the configuration and hands them to etcd.

    The installer and the endpoint are stand-ins, and what sets one control
    plane apart from another is left out: the etcd section takes none of it.
    """
    patches = talos.patches(installer='installer.example/image:tag', site=conventions.Site.CLOUD, role='controlplane')
    rendered = process_sessions.run(
        [
            pinned_tools.located('talosctl'),
            'gen',
            'config',
            conventions.CLUSTER_NAME,
            'https://endpoint.example:6443',
            '--output-types=controlplane',
            '--with-docs=false',
            '--with-examples=false',
            *(f'--config-patch={patch}' for patch in patches),
            '--output=-',
        ],
        cwd=cwd,
        text=True,
        timeout=TIMEOUT,
        check=True,
    ).stdout
    (machine,) = [
        document
        for document in cast('list[dict[str, Any]]', list(yaml.safe_load_all(rendered)))
        if 'kind' not in document
    ]
    extra = cast('dict[str, str | list[str]]', machine['cluster']['etcd']['extraArgs'])
    return [
        f'--{flag}={value}'
        for flag, values in extra.items()
        for value in ([values] if isinstance(values, str) else values)
    ]


def stopped_at(directory: Path, stderr: str) -> bool:
    """Whether etcd's log, a JSON object a line, says it gave up on `directory`."""
    entries = [cast('dict[str, Any]', json.loads(line)) for line in stderr.splitlines() if line.startswith('{')]
    return any(entry['level'] == 'fatal' and entry.get('dir') == str(directory) for entry in entries)


def test_etcd_accepts_every_flag_a_control_plane_gives_it(
    request: pytest.FixtureRequest, tmp_path: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    flags = rendered_flags(tmp_path)
    pin = CONTROL_PLANE_PINS['etcd']
    etcd = image_busybox.copied(pin, BINARY, image_busybox.cache_directory(request.config, tmp_path_factory))
    no_directory = tmp_path / 'data'
    no_directory.touch()

    # An empty environment, since etcd reads any flag it is not given from `ETCD_<FLAG>`.
    done = process_sessions.run(
        [str(etcd), *flags, f'--data-dir={no_directory}'], cwd=tmp_path, env={}, text=True, timeout=TIMEOUT
    )

    assert stopped_at(no_directory, done.stderr), f'etcd {pin.tag} refuses {flags}:\n{done.stderr}'
