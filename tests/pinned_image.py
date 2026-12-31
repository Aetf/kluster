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
runs, and its two servers' (`APPLIANCE_SERVERS`), which that suite runs by the
reference the box does and does not pull. The emulator a case
runs an image of the gateway's under is pinned here too (`EMULATOR`): the
gateway is arm64, and the machines that run the suite are not. None is pinned in a
test module, since the census reads every pin and no module imports a test
module (framework/testing.md §2). The image is pulled from Google's mirror
where its repository is Docker Hub's, by digest (`source`, `pulled`), and only
where it is not already local.

**Every image a case pulls is in one census** (`census`), and `pulled`
refuses an image the census does not hold, by its name, so a pull added
without its entry fails on its first run. CI fetches ahead of the suite what
each part runs of it: `pytest --pull-images` (`PULL_IMAGES`, registered in
`conftest`) pulls the census, or with `--part` that part's images
(`suite_parts.images_of`), and exits before collecting anything
(`pull_images`), and the `Images` step of `checks.yml` runs it before `Tests`
(framework/ci.md §3). A pull inside the suite competes with the four
workers' containers, and with the other workers pulling the same image for
a module fixture of their own, and has been seen at a fraction of the rate
the same runner pulls at idle; pulled ahead, every image is local when the
cases ask for it, and `pulled`'s bound stays the stop-loss for one the step
did not fetch. The step pulls one image at a time into each of the image
stores podman is configured with (`Store`), and retries a pull a registry
answered "too many requests", the answer that means "try again later" (RFC
6585): Google's mirror limits requests by address, as Docker Hub does, and
podman does not retry it.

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

import contextlib
import fcntl
import functools
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import deque
from collections.abc import Callable, Generator, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import process_sessions
import pytest
import suite_parts

from kluster.lib.state_backend import settings
from kluster.lib.versions import ImagePin, Versions, read_versions

ROOT = Path(__file__).resolve().parents[1]

#: Docker Hub's prefix on a pinned repository, and Google's mirror of it.
DOCKER_HUB = 'docker.io/'
DOCKER_HUB_MIRROR = 'mirror.gcr.io/'

#: The bound on a pull a case makes, which reaches a registry: a stop-loss,
#: below the case bound, which nothing asserts on. On CI the `Images` step has
#: pulled the images of the part already, so there it bounds only the pull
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

#: The images of the state-backend box's servers, Postgres and the pooler in
#: front of it, as its settings pin them. `tests/test_state_roles.py` runs each
#: by the reference the box does, its tag and digest, and skips where that is
#: not local. So `pull_images` gives each the tag of its pin, which a pull by
#: the digest leaves out, and every part pulls them, whatever the record says:
#: a record that missed them would have the module skip and nothing fail.
APPLIANCE_SERVERS = tuple(ImagePin(*settings.IMAGES[name]) for name in ('postgres', 'pgbouncer'))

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
#: The images a case mounts as a volume, `--mount=type=image`, by repository.
#: podman finds the image of such a mount in its primary store alone, and fails
#: it with `layer not known` where another holds it, so `pull_images` pulls
#: these there, and nothing else where there are more stores: a mount of an
#: image this leaves out then fails on its first run in CI.
MOUNTED = frozenset({'ghcr.io/pgsty/cnpg/vchord', EMULATOR.repository})
#: The repositories of the images the running case has asked for, until
#: `conftest` puts them on its report.
asked_for: set[str] = set()
#: The lock a pull in the middle of a run holds, since two at once would write
#: podman's primary store (`Store` says what comes of that). It is the user's
#: in one temporary directory: every run that shares the directory shares it,
#: and a run with a `/tmp` of its own holds its own workers to it. The kernel
#: frees it with the process that holds it, however that ends.
PULL_LOCK = Path(tempfile.gettempdir()) / f'kluster-image-pull-{os.getuid()}.lock'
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
    """Every image a case pulls: the `DEPLOYED` pins, the control plane's, `VICTORIA_METRICS_OPERATOR`, `BARMAN_CLOUD_SIDECAR`, `APPLIANCE_RCLONE`, `APPLIANCE_SERVERS` and `EMULATOR`.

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
            *APPLIANCE_SERVERS,
            EMULATOR,
        }
    )


def _local(reference: str, env: Mapping[str, str] | None = None) -> bool:
    return (
        process_sessions.run(['podman', 'image', 'exists', reference], timeout=COMMAND_TIMEOUT, env=env).returncode == 0
    )


def ask_for(image: ImagePin) -> None:
    """Notes that the running case reads or runs `image`, whether or not it has to be fetched, for the record of its module.

    A case that takes an image's files out of a cache notes the image as well,
    since the module may be the one to fill the cache in the next run. An image
    the census does not hold fails the case, naming it.
    """
    if image not in census():
        pytest.fail(
            f'{image} is not in the census of images the suite pulls: name it in `pinned_image.census`, '
            'so that CI pulls it ahead of the tests'
        )
    asked_for.add(image.repository)


def pulled(image: ImagePin, *, timeout: int = PULL_TIMEOUT) -> str:
    """`source(image)`, pulled first where it is not local, the pull bounded by `timeout`.

    An image whose download is over half a gigabyte passes `LARGE_PULL_TIMEOUT`.

    One such pull runs at a time (`PULL_LOCK`), and one that had to wait looks
    again before it pulls, since another worker may have fetched the image
    meanwhile. `timeout` counts from the pull's turn. The wait for the turn has
    the case's own bound over it and no other, so a case can fail there with
    its pull never begun; the note on the failure says what to do.
    """
    ask_for(image)
    reference = source(image)
    if _local(reference):
        return reference
    try:
        with PULL_LOCK.open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not _local(reference):
                _ = process_sessions.run(['podman', 'pull', '--quiet', reference], timeout=timeout, check=True)
    except BaseException as error:
        error.add_note(
            f'{image} was not local, so the case had to pull it. In CI the `Images` step pulls it ahead of the cases '
            'where tests/module-record.json names it for the module: write the record again (framework/testing.md §1). '
            f'On a workstation, `pytest {PULL_IMAGES}` pulls every image ahead of a run'
        )
        raise
    return reference


class PullFailed(Exception):
    """A pull of `pull_images` that failed, or that the registry still refused after the last attempt."""


class Store(NamedTuple):
    """One of podman's image stores, as `pull_images` fills it.

    A store is filled by one podman process at a time: with two writing layers
    into one at once, one's recovery of stale staging directories can remove a
    directory the other is still filling, and that pull fails with ENOENT
    (podman-container-tools/podman#29641). So pulls run side by side only into
    stores of their own.

    That is a workaround, and the layer is this class, `_stores`, `MOUNTED`
    and the `additionalimagestores` that the `Podman` step of `checks.yml`
    writes. It comes out whole, for several pulls at once into the one store,
    once `mise.ci.toml` pins a podman release that upstream names as fixing
    the race, which cannot be produced on demand and so fails nothing here.
    """

    #: The environment in which podman has this store alone, or `None` for the
    #: caller's own, where podman is configured with no store but its primary.
    env: Mapping[str, str] | None
    #: Whether this is podman's primary store, the one it creates containers in.
    primary: bool


@contextlib.contextmanager
def _stores() -> Generator[list[Store]]:
    """podman's primary store, and each additional image store its configuration names.

    podman reads the images of an additional store beside the primary's and
    writes none there, so each is filled by a podman whose configuration has it
    as the primary. That configuration names no other store: podman would
    otherwise read those while they are written, and leave out of an image a
    layer another of them holds.
    """
    info = process_sessions.run(['podman', 'info', '--format', 'json'], timeout=COMMAND_TIMEOUT, check=True)
    store = json.loads(info.stdout)['store']
    additional: list[str] = store['graphOptions'].get('additionalImageStores', [])
    if not additional:
        yield [Store(None, primary=True)]
        return
    with tempfile.TemporaryDirectory() as directory:
        stores: list[Store] = []
        for index, graph_root in enumerate([store['graphRoot'], *additional]):
            configuration = Path(directory) / f'{index}.conf'
            run_root = Path(directory) / str(index) if index else store['runRoot']
            configuration.write_text(
                f'[storage]\ndriver = "{store["graphDriverName"]}"\n'
                f'graphroot = "{graph_root}"\nrunroot = "{run_root}"\n'
            )
            env = os.environ | {'CONTAINERS_STORAGE_CONF': str(configuration)}
            stores.append(Store(env, primary=not index))
        yield stores


def _tag(image: ImagePin, store: Store) -> None:
    """Gives an image of `APPLIANCE_SERVERS`, local in `store`, the tag of its pin, and leaves any other as it is."""
    if image in APPLIANCE_SERVERS:
        tag = ['podman', 'tag', source(image), f'{image.repository}:{image.tag}']
        _ = process_sessions.run(tag, timeout=COMMAND_TIMEOUT, check=True, env=store.env)


def _fetched(image: ImagePin, store: Store, wait: Callable[[float], None]) -> str:
    """Pulls `image` into `store` where it is not there, and says what it took; a "too many requests" answer is retried after a wait."""
    reference = source(image)
    if _local(reference, store.env):
        _tag(image, store)
        return f'{image} is already local'
    started = time.monotonic()  # noqa: TID251 -- how long the pull took, printed and judged by nothing
    for attempt in range(1, RATE_LIMIT_ATTEMPTS + 1):
        print(f'pulling {image}', flush=True)
        try:
            done = process_sessions.run(
                ['podman', 'pull', '--quiet', reference], timeout=LARGE_PULL_TIMEOUT, env=store.env
            )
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
    _tag(image, store)
    size = process_sessions.run(
        ['podman', 'image', 'inspect', '--format', '{{.Size}}', reference],
        timeout=COMMAND_TIMEOUT,
        check=True,
        env=store.env,
    )
    took = time.monotonic() - started  # noqa: TID251 -- how long the pull took, printed and judged by nothing
    return f'{suite_parts.pulled_line(image.repository, took)}: {image}, {int(size.stdout) / 1e6:.0f} MB on disk'


def pull_images(
    images: Iterable[ImagePin],
    *,
    wait: Callable[[float], None] = time.sleep,  # noqa: TID251 -- the real default of a wait a case replaces
) -> int:
    """Pulls each of `images` that is not local, and returns the exit status: 1 where any failed.

    The stores (`Store`) are filled side by side, each with the next of
    `images` once its last is done, but for the primary, which takes the `MOUNTED`
    alone where there are others. A machine whose podman has one store, as a
    workstation's does, pulls one image at a time.

    Each pull takes `LARGE_PULL_TIMEOUT`, whatever its size, since the step
    reads no image's size. A pull the registry answers "too many requests" is tried
    `RATE_LIMIT_ATTEMPTS` times in all; any other failure fails it at once.
    Every image is tried either way, and each that failed is named at the
    end, with podman's error: a failure of the pull, or of a podman command
    around it, the check for a local copy or the size read after it.
    """
    images = list(images)
    failed: list[str] = []

    def one(image: ImagePin, store: Store) -> None:
        try:
            print(_fetched(image, store, wait), flush=True)
        except PullFailed as error:
            failed.append(str(error))
        except (subprocess.SubprocessError, ValueError) as error:
            # A podman command around the pull that failed or ran past its bound.
            failed.append(f'{image}: {error}')

    def fill(store: Store, left: deque[ImagePin]) -> None:
        while True:
            try:
                image = left.popleft()
            except IndexError:
                return
            one(image, store)

    with _stores() as stores:
        print(f'pulling the {len(images)} images the suite runs into {len(stores)} stores side by side', flush=True)
        alone = len(stores) == 1
        mounted = deque(image for image in images if alone or image.repository in MOUNTED)
        others = deque(image for image in images if image not in mounted)
        with ThreadPoolExecutor(len(stores)) as pool:
            _ = list(pool.map(fill, stores, [mounted if store.primary else others for store in stores]))
    for line in failed:
        print(f'failed to pull {line}', flush=True)
    return 1 if failed else 0
