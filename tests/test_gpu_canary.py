"""The GPU canary's `video` program, run in the image it is deployed in, on a device that is no GPU."""

from __future__ import annotations

import uuid
from pathlib import Path

import process_sessions
import pytest
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, LARGE_PULL_TIMEOUT, pinned, pulled, require_podman

from kluster.components.gpu import canary as gpu_canary

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_gpu_canary`.
LABEL = f'kluster-test={Path(__file__).stem}'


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
