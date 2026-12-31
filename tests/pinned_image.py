"""A pinned image, pulled by its digest for a case that runs it or reads a file out of it.

A pin is the one `versions/` holds (`pinned`) where the deployment pulls
the image, so a move of the pin moves what the suite runs with it. An image
nothing deploys is pinned in the helper module the suites that run it share,
beside what keeps the pin on the fleet's: today the control plane's, in
`tests/control_plane.py`, the Kubernetes components' at the release
`versions:kubernetes` pins and `etcd`'s held to the Talos release's listing.
An image the deployment pulls through a chart's default, with no pin of its
own under `versions/`, is pinned here, beside the census: the
VictoriaMetrics operator's (`VICTORIA_METRICS_OPERATOR`), which
`tests/test_operator_updates.py` runs, and whose tag, and the release the
image itself declares, it holds to the release `update_crds` records of the
chart (`packages/crds/app-versions.json`); and the Barman Cloud plugin's
sidecar (`BARMAN_CLOUD_SIDECAR`), which `tests/test_apps_database.py` runs, and
whose tag `tests/test_cnpg_layers.py` holds to the same record. An image the
state-backend box pulls is pinned in its settings, and the census reads it
there: today rclone's (`APPLIANCE_RCLONE`), whose binary the box's suite
runs. The emulator a case
runs an image of the gateway's under is pinned here too (`EMULATOR`): the
gateway is arm64, and the machines that run the suite are not. None is pinned in a
test module, since the census reads every pin and no module imports a test
module (framework/testing.md §2). The image is pulled from Google's mirror
where its repository is Docker Hub's, by digest (`source`, `pulled`), and only
where it is not already local.

**Every image a case pulls is in one census** (`census`), and `pulled`
refuses an image the census does not hold, by its name, so a pull added
without its entry fails on its first run. The census is what CI fetches
ahead of the suite: `pytest --pull-images` (`PULL_IMAGES`, registered in
`conftest`) pulls the whole of it and exits before collecting anything
(`pull_images`), and the `Images` step of `checks.yml` runs it before `Tests`
(framework/ci.md §3). A pull inside the suite competes with the four
workers' containers, and with the other workers pulling the same image for
a module fixture of their own, and has been seen at a fraction of the rate
the same runner pulls at idle; pulled ahead, every image is local when the
cases ask for it, and `pulled`'s bound stays the stop-loss for one the step
did not fetch. The step pulls `PULLS_AT_ONCE` images at a time, and retries
a pull a registry answered "too many requests", the answer that means "try
again later" (RFC 6585): Google's mirror limits requests by address, as
Docker Hub does, and podman does not retry it.

**The cases run where podman is on `PATH`.** Anywhere else such a case is
skipped, naming why, except on CI's runner, which has podman and where the
case must run: there it fails (`require_podman`). Pulling a pinned image is a
network call a unit test otherwise does not make (framework/testing.md §7):
what the image carries is the deployment's only by being read out of it.

A container a case starts from it carries `--rm`, a `--timeout` at
`CONTAINER_TIMEOUT` and its module's label, and is named for the teardown
that removes it, armed before the command that creates it
(framework/testing.md §1).
"""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import process_sessions
import pytest

from kluster.lib.state_backend import settings
from kluster.lib.versions import ImagePin, Versions, read_versions

ROOT = Path(__file__).resolve().parents[1]

#: Docker Hub's prefix on a pinned repository, and Google's mirror of it.
DOCKER_HUB = 'docker.io/'
DOCKER_HUB_MIRROR = 'mirror.gcr.io/'

#: The bound on a pull a case makes, which reaches a registry: a stop-loss,
#: below the case bound, which nothing asserts on. On CI the `Images` step has
#: pulled every image of the census already, so there it bounds only the pull
#: of an image the step did not fetch; on a workstation it bounds every pull
#: of an image that is not local. An image's size here is its download, the
#: compressed layers its manifest lists for the platform, which a reviewer can
#: read before pulling it. This bound is for a download of up to half a
#: gigabyte; the largest a case pulls inside it is the drill client's,
#: `database-restore-drill`, at 0.32 GB. A larger download takes
#: `LARGE_PULL_TIMEOUT`.
PULL_TIMEOUT = 45
#: The bound on a pull a case makes of an image whose download is over half a
#: gigabyte, which the caller passes to `pulled` and builds its case bound on:
#: the caller names the pin, and the size is the pin's. One figure sized for
#: these would hold a stalled pull of a small image as long, in every case that
#: pulls one, and a case that pulls several images adds the bound once for
#: each. The basis is `immich-server` v3.3.3, a 0.61 GB download: a cold pull
#: takes 16 s on a workstation and took more than `PULL_TIMEOUT` on CI's
#: runner, where the suite's other cases run beside it. The bound is an order
#: of magnitude above the first and several times the second's floor.
#:
#: It is also each pull's bound in `pull_images`, whatever the image's size:
#: the step reads no image's size, so every pull there takes the bound of the
#: largest downloads.
LARGE_PULL_TIMEOUT = 300
#: The bound on each other podman command, every one local.
COMMAND_TIMEOUT = 30
#: How long a container a case starts may run: the run's outer bound
#: (framework/testing.md §1.2).
CONTAINER_TIMEOUT = 3600

#: The image of the VictoriaMetrics operator the stack chart installs: the
#: operator chart's default, at the release the cluster runs.
VICTORIA_METRICS_OPERATOR = ImagePin(
    'docker.io/victoriametrics/operator',
    'v0.74.0',
    'sha256:c4fde419a4f03c7c45d7ee554e7039c12c75af161f7f7e1baef1b343015e3df9',
)

#: The image of the sidecar the Barman Cloud plugin puts beside an instance and
#: a recovery: the plugin chart's default, at the release the cluster runs.
BARMAN_CLOUD_SIDECAR = ImagePin(
    'ghcr.io/cloudnative-pg/plugin-barman-cloud-sidecar',
    'v0.14.0',
    'sha256:9880817c285c7afa4d195da2145064d21907405489ed6ec39abe59b1feb558a4',
)

#: The image the state-backend box uploads its dumps with, as its settings
#: pin it, apart from the cluster's rclone pins under `versions/`.
APPLIANCE_RCLONE = ImagePin(settings.RCLONE_REPOSITORY, settings.RCLONE_TAG, settings.RCLONE_DIGEST)

#: The emulator that runs a program of an arm64 image on an amd64 machine:
#: `qemu-user`, linked statically, so it runs mounted into that image's own
#: container, and the host needs no `binfmt_misc` handler, which CI's runner
#: lacks. What moves it is a row of docs/operations.md §1.
EMULATOR = ImagePin(
    'docker.io/tonistiigi/binfmt',
    'qemu-v10.2.3',
    'sha256:400a4873b838d1b89194d982c45e5fb3cda4593fbfd7e08a02e76b03b21166f0',
)
#: The emulator inside `EMULATOR`. It takes the program's path, then the
#: program's own name, which is its `argv[0]`, and then its arguments.
EMULATOR_ARM64 = 'usr/bin/qemu-aarch64'

#: The pins under `versions/` a case pulls, by the name `pinned` takes.
DEPLOYED = (
    'auth-canary',
    'authelia',
    'authelia-redis',
    'database-restore-drill',
    'device-relay',
    'etcd-verify',
    'etcd-verify-bucket',
    'exim',
    'gateway-caddy',
    'hath',
    'hath-exporter',
    'immich-database',
    'immich-redis',
    'immich-server',
    'immich-vchord',
    'issue-receiver',
    'jellyfin',
    'logs-agent',
    'logs-store',
    'matrix',
    'metrics-backup',
    'metrics-bucket',
    'metrics-history',
    'metrics-restore',
    'metrics-snapshot',
    'oci-sdk',
    'qbittorrent',
    'seedwatch',
    'shoko',
    'splitpro',
    'splitpro-database',
    'spoolman',
    'start-wait',
    'static-site',
    'static-site-git-sync',
    'stdiscosrv',
    'syncthing',
    'syncthing-config',
    'volsync-mover',
)

#: The option `pytest` takes to pull the census and exit (`pull_images`).
PULL_IMAGES = '--pull-images'
#: How many pulls `pull_images` runs at once: one, a workaround for a race in
#: podman's storage library, `go.podman.io/storage`
#: (podman-container-tools/podman#29641). With two podman processes writing
#: layers into one store at once, one's recovery of stale staging directories
#: can remove a directory the other is still filling. The pull that lost it
#: fails with ENOENT: `rename …/temp-dir-…/0-addition …: no such file or
#: directory`, or `unpacking failed` naming a file of the layer. The one that
#: removed it can fail too: `error removing stale temp dir: … directory not
#: empty`. With one pull at a time, and each pull's podman commands run one
#: after another, one podman process at most holds the store, and the race
#: has no second party. This value is the whole workaround: once a podman
#: release that fixes the issue is the one `mise.ci.toml` pins, it goes back
#: to four, one per core of CI's runner. Nothing here can observe that day:
#: the race cannot be produced on demand, and until upstream names the
#: release that fixes it there is no version for a step to read, so this
#: condition is the layer's whole guard.
PULLS_AT_ONCE = 1
#: How many times `pull_images` tries a pull a registry keeps answering "too
#: many requests", and the wait before the first retry, which doubles with
#: each one after it: 15, 30, 60 and 120 seconds, under four minutes in all.
RATE_LIMIT_ATTEMPTS = 5
RATE_LIMIT_FIRST_WAIT = 15
#: What podman's error carries where the registry answered 429: `too many
#: requests to registry`, and Docker Hub's code `TOOMANYREQUESTS`.
TOO_MANY_REQUESTS = re.compile(r'too\s*many\s*requests', re.IGNORECASE)


def pinned(name: str) -> ImagePin:
    """The image `versions:image-<name>` pins under `versions/`, the reference the deployment pulls."""
    return Versions(read_versions(ROOT / 'versions')).image[name]


def require_podman(why: str) -> None:
    """Skips the calling case where podman is not on `PATH`, saying `why` it needs podman, and fails it there on CI's runner."""
    if shutil.which('podman') is not None:
        return
    reason = f'podman is not on PATH, and {why}'
    # GitHub sets `GITHUB_ACTIONS` on every job's runner, which has podman.
    if os.environ.get('GITHUB_ACTIONS') == 'true':
        pytest.fail(f'{reason}; CI runs these cases')
    pytest.skip(reason)


def source(image: ImagePin) -> str:
    """The reference `image` is pulled by here: its digest, from Google's mirror where the repository is Docker Hub's.

    Docker Hub limits anonymous pulls per address, and CI's runner shares its
    address, so a pull from Docker Hub itself fails at random there
    (framework/ci.md §3 says the same of the Postgres image). By the digest,
    a registry serves the pinned image or nothing.
    """
    repository = image.repository
    if repository.startswith(DOCKER_HUB):
        repository = DOCKER_HUB_MIRROR + repository.removeprefix(DOCKER_HUB)
    return f'{repository}@{image.digest}'


@functools.cache
def census() -> frozenset[ImagePin]:
    """Every image a case pulls: the `DEPLOYED` pins, the control plane's, `VICTORIA_METRICS_OPERATOR`, `BARMAN_CLOUD_SIDECAR`, `APPLIANCE_RCLONE` and `EMULATOR`.

    `control_plane` is imported here rather than at the top, since it
    imports this module.
    """
    import control_plane

    return frozenset(
        {
            *(pinned(name) for name in DEPLOYED),
            *control_plane.CONTROL_PLANE_PINS.values(),
            VICTORIA_METRICS_OPERATOR,
            BARMAN_CLOUD_SIDECAR,
            APPLIANCE_RCLONE,
            EMULATOR,
        }
    )


def _local(reference: str) -> bool:
    return process_sessions.run(['podman', 'image', 'exists', reference], timeout=COMMAND_TIMEOUT).returncode == 0


def pulled(image: ImagePin, *, timeout: int = PULL_TIMEOUT) -> str:
    """`source(image)`, pulled first where it is not local, the pull bounded by `timeout`.

    An image whose download is over half a gigabyte passes `LARGE_PULL_TIMEOUT`.
    An image the census does not hold fails the case, naming it.
    """
    if image not in census():
        pytest.fail(
            f'{image} is not in the census of images the suite pulls: name it in `pinned_image.census`, '
            'so that CI pulls it ahead of the tests'
        )
    reference = source(image)
    if not _local(reference):
        _ = process_sessions.run(['podman', 'pull', '--quiet', reference], timeout=timeout, check=True)
    return reference


class PullFailed(Exception):
    """A pull of `pull_images` that failed, or that the registry still refused after the last attempt."""


def _fetched(image: ImagePin, wait: Callable[[float], None]) -> str:
    """Pulls `image` where it is not local, and says what it took; a "too many requests" answer is retried after a wait."""
    reference = source(image)
    if _local(reference):
        return f'{image} is already local'
    started = time.monotonic()  # noqa: TID251 -- how long the pull took, printed and judged by nothing
    for attempt in range(1, RATE_LIMIT_ATTEMPTS + 1):
        print(f'pulling {image}', flush=True)
        try:
            done = process_sessions.run(['podman', 'pull', '--quiet', reference], timeout=LARGE_PULL_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise PullFailed(f'{image}: the pull ran past its {LARGE_PULL_TIMEOUT} s bound') from None
        if done.returncode == 0:
            break
        error = done.stderr.decode().strip()
        if not TOO_MANY_REQUESTS.search(error) or attempt == RATE_LIMIT_ATTEMPTS:
            raise PullFailed(f'{image}: {error}')
        delay = RATE_LIMIT_FIRST_WAIT * 2 ** (attempt - 1)
        print(f'{image}: the registry answered "too many requests"; trying again in {delay} s', flush=True)
        wait(delay)
    size = process_sessions.run(
        ['podman', 'image', 'inspect', '--format', '{{.Size}}', reference], timeout=COMMAND_TIMEOUT, check=True
    )
    took = time.monotonic() - started  # noqa: TID251 -- how long the pull took, printed and judged by nothing
    return f'pulled {image}: {int(size.stdout) / 1e6:.0f} MB on disk, in {took:.1f} s'


def pull_images(
    images: Iterable[ImagePin],
    *,
    wait: Callable[[float], None] = time.sleep,  # noqa: TID251 -- the real default of a wait a case replaces
) -> int:
    """Pulls each of `images` that is not local, `PULLS_AT_ONCE` at a time, and returns the exit status: 1 where any failed.

    Each pull takes `LARGE_PULL_TIMEOUT`, whatever its size, since the step
    reads no image's size. A pull the registry answers "too many requests" is tried
    `RATE_LIMIT_ATTEMPTS` times in all; any other failure fails it at once.
    Every image is tried either way, and each that failed is named at the
    end, with podman's error: a failure of the pull, or of a podman command
    around it, the check for a local copy or the size read after it.
    """
    images = sorted(images)
    print(f'pulling the {len(images)} images the suite runs, {PULLS_AT_ONCE} at a time', flush=True)
    failed: list[str] = []

    def one(image: ImagePin) -> None:
        try:
            print(_fetched(image, wait), flush=True)
        except PullFailed as error:
            failed.append(str(error))
        except (subprocess.SubprocessError, ValueError) as error:
            # A podman command around the pull that failed or ran past its bound.
            failed.append(f'{image}: {error}')

    with ThreadPoolExecutor(PULLS_AT_ONCE) as pool:
        _ = list(pool.map(one, images))
    for line in failed:
        print(f'failed to pull {line}', flush=True)
    return 1 if failed else 0
