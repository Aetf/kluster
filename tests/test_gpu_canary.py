"""The GPU canary goes with the GPU's consumers: the `apps` program declares it when a component it wires uses the GPU, and not otherwise.

The program runs whole, as its stack file holds it (`apps_program.declared`).
The consumer is a component of the shape every component whose pods use the
GPU has: it holds its namespace's request as its `gpu`
(`kluster.components.gpu.uses_gpu`). The canary's rules are held to their
playbook by the playbook gate (`apps_program.assert_playbooks_resolve`), over
the program that declares them.

The canary's `video` program runs in the image it is deployed in, on a device
that is no GPU.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import apps_program
import process_sessions
import pulumi
import pytest
import pytest_asyncio
from component_census import stated
from mock_monitor import Recorder
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, LARGE_PULL_TIMEOUT, pinned, pulled, require_podman

from kluster.components.gpu import GpuRequest, gpu_request
from kluster.components.gpu import canary as gpu_canary
from kluster.components.gpu.canary import GpuCanary
from kluster.components.monitoring.operator_objects import type_token
from putils import Component

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_gpu_canary`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: The pins of the canary's images, in a form no real pin takes, which the
#: program reads only once it declares the canary.
CANARY_IMAGES = {
    'versions:image-immich-server': f'registry.example.invalid/video:v9.38.0@sha256:{"c" * 64}',
    'versions:image-immich-machine-learning': f'registry.example.invalid/compute:v9.38.0@sha256:{"d" * 64}',
}


class _GpuConsumer(Component, pulumi_type='kluster:test:GpuConsumer'):
    """A component whose pods use the GPU, wired where the program wires the relay: it holds its namespace's request."""

    gpu: GpuRequest

    def __init__(self, name: str, *, opts: pulumi.ResourceOptions | None = None, **_: object) -> None:
        super().__init__(name, opts=opts)
        self.gpu = gpu_request(f'{name}-gpu', namespace='a-namespace', opts=self.child_opts())
        self.register_outputs({})


def _canaries(monitor: Recorder) -> list[object]:
    return [request for request in monitor.registrations.values() if request.type == stated(GpuCanary)]


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def consuming() -> Recorder:
    """The program with the relay replaced by a component whose pods use the GPU."""
    from kluster.stacks import apps as program

    with pytest.MonkeyPatch.context() as patching:
        patching.setattr(program, 'Exim', _GpuConsumer)
        return await apps_program.declared(config=CANARY_IMAGES)


@pytest.mark.asyncio
async def test_the_program_declares_no_canary_while_no_component_it_wires_uses_the_gpu() -> None:
    assert _canaries(await apps_program.declared(config=CANARY_IMAGES)) == []


def test_the_program_declares_one_canary_once_a_component_it_wires_uses_the_gpu(consuming: Recorder) -> None:
    assert len(_canaries(consuming)) == 1


def test_the_canarys_rules_resolve_to_their_playbook(consuming: Recorder) -> None:
    """Every alerting rule the program declares with the canary resolves to its playbook: the canary's two."""
    rules = [
        rule
        for declared in consuming.of_type(type_token('VMRule'))
        for group in declared.inputs['spec']['groups']
        for rule in group['rules']
        if 'alert' in rule
    ]

    assert rules, 'the program declared no rule'
    apps_program.assert_playbooks_resolve(rules)


@pytest.mark.timeout(LARGE_PULL_TIMEOUT + 3 * COMMAND_TIMEOUT)
def test_the_video_program_fails_in_the_pinned_image_where_the_device_is_no_gpu() -> None:
    """ffmpeg refuses the device, rather than encode without it, and a release whose ffmpeg went on in software turns this red.

    The device is `/dev/null` in a render node's place: a character device
    anyone opens for reading, so the program gets as far as ffmpeg.
    """
    require_podman("the canary's program runs in the pinned image it is deployed in")
    # The image's download is over half a gigabyte.
    reference = pulled(pinned('immich-server'), timeout=LARGE_PULL_TIMEOUT)
    programs = Path(gpu_canary.__file__).parent / 'templates'
    container = f'kluster-test-gpu-canary-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(container, timeout=COMMAND_TIMEOUT):
        done = process_sessions.run(
            [
                'podman', 'run', '--rm', f'--timeout={CONTAINER_TIMEOUT}', f'--label={LABEL}',
                process_sessions.LOG_TO_FILE, f'--name={container}', '--network=none', '--read-only',
                f'--user={gpu_canary.CANARY_USER}:{gpu_canary.CANARY_USER}', '--cap-drop=all',
                '--security-opt=no-new-privileges',
                # A tmpfs over the volume the image declares, so that the container leaves no volume.
                '--tmpfs=/data',
                f'--volume={programs}:/canary:ro', '--volume=/dev/null:/dev/dri/renderD128',
                '--entrypoint', 'sh', reference, '/canary/video.sh',
            ],
            timeout=COMMAND_TIMEOUT,
            text=True,
        )  # fmt: skip

    # The line is the program's own, which podman's failures and the shell's do
    # not print; the program prints it for an ffmpeg the image lacks as well, a 127.
    assert 'gpu-canary: FAILED — ffmpeg could not encode' in done.stdout, done
    assert done.returncode != 127, done
