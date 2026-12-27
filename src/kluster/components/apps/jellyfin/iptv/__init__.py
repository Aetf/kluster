"""iptv-api beside jellyfin: the source of its live TV, CCTV's and the provinces' satellite channels.

Public playlists list the streams of these channels, most of them dead, too
slow from here, or duplicates. [iptv-api](https://github.com/Guovin/iptv-api)
reads the playlists, measures the streams listed for each channel until a few
pass, and keeps those, the fastest first. One pod runs it, in two containers that share its output directory:

-   `update` is iptv-api's own program, which makes a pass at its start and
    then once a day, from the files of `config/`: its settings, the
    channels, the playlists, the streams added to them, the guide's source and
    the sources left out.
-   `serve` runs `serve.py`, a program of this package's, in the same image for
    its interpreter. It is what jellyfin reads, and its docstring says at which
    paths.

**A playback is led to a stream that keeps up.** A pass measures a stream once a
day, and one that was fast then can arrive slower than it plays in the evening,
while it still answers. So `serve` measures a channel's kept streams again when
it is played, and chooses by that (`serve.led_to`). It chooses once: a stream
that slows down later is left by playing the channel again.

**A channel is at the same URL whatever the last pass found.** Jellyfin tells
channels apart by the hash of their URLs (its `M3uParser`), and a refresh of
its guide deletes the ones it no longer finds. A channel created in the refresh
that deletes its predecessor, as a changed URL makes it, has none of what users
marked on the old one. So the list names every channel declared, each at a URL
of `serve`'s, which redirects to a stream when the channel is played. A refresh
that finds the list unanswered deletes every channel; the next one that finds
it brings them back, with what was marked on them.

**Jellyfin's side is the dashboard's**, under Live TV, and stays in the
server's own data: an M3U tuner at
`http://iptv.jellyfin.svc:8080/channels.m3u`, and an XMLTV guide at
`http://iptv.jellyfin.svc:8080/guide.xml`. A channel's URL resolves inside the
cluster alone, and no client is given it to play directly: the server offers
that for no URL that ends as a playlist's does (its `M3UTunerHost`), as every
channel's does. Its guide refresh is set to run every few hours: the guide
reaches from one day to two past the pod's daily pass, by channel, and the
server's default, once in 24 hours from its start, can leave a channel without
programmes until it comes round.

**What plays may be another channel than the one listed**, or a relay's own
advertisements over it. iptv-api cannot tell, so a source found to play another
channel, or advertisements of its own most of the time, goes into
`config/blacklist.txt`, by a part of its URL that names it. A relay that plays
them less often stays. `serve` logs the stream of every playback.

**The pod runs at the home site**, where jellyfin plays the streams, since a
pass measures them over the uplink of the node it runs on.

**It holds nothing worth keeping.** The output is an `emptyDir`, which a new pod
fills in its first pass; until that ends, in minutes, no channel has a stream. A
first pass that reaches no playlist leaves every channel that
`config/streams.txt` does not have without one until the next day's, and no
alert says so: whoever watches finds it, and deleting the pod makes a pass at
once. In a pod that has made a pass, a channel for which the next one keeps
nothing stays at the streams it had.

**It reaches nothing private.** The playlists are strangers', and so are the
streams, which iptv-api hands to ffmpeg. So the pod has no credential and no
claim, its namespace declares no reach, and the namespace's egress block keeps
it off private space. It has no route: the namespace's own pods reach it, by
its Service.

The image is `guovern/iptv-api`, pinned as `versions:image-iptv`. Its
entrypoint also starts a web server and an RTMP relay, as root; neither
container runs it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath

import pulumi
import pulumi_kubernetes as k8s

from kluster.components.apps.jellyfin.iptv import serve
from kluster.components.apps.pod import pod
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Cpu,
    Estimate,
    Memory,
    Resources,
    at_home,
    immutable_config_map,
    restricted_container,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = ('CONFIG', 'LABELS', 'NAME', 'PORT', 'USER', 'Iptv')

#: Its Deployment's and its Service's name, in jellyfin's namespace. It and
#: `PORT` are in the URL of the tuner and of every channel, which jellyfin's
#: database knows them by: another value is typed into the dashboard again, and
#: makes every channel a new one (`serve.channel_list`).
NAME = 'iptv'

#: The labels its pod carries and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port `serve` listens on, which its Service forwards on unchanged; a
#: part of each channel's URL, as `NAME` is.
PORT = 8080

#: The user and group both containers run as. The image names none, and its
#: files are readable by any.
USER = 1000

#: iptv-api's directory in the image, which it finds its files under: its
#: configuration in `config`, and what it writes in `output`.
_ROOT = PurePosixPath('/iptv-api')
_OUTPUT = str(_ROOT / 'output')

#: The file iptv-api reads its channels from, which `serve` reads too.
_CHANNELS = 'demo.txt'

#: Each file of `config/`, by the name iptv-api reads it under. Its other
#: files are the image's, the aliases a channel is listed under among them.
CONFIG: Mapping[str, str] = {
    'config.ini': 'settings.ini',
    _CHANNELS: 'channels.txt',
    'subscribe.txt': 'playlists.txt',
    'local.txt': 'streams.txt',
    'epg.txt': 'guides.txt',
    'blacklist.txt': 'blacklist.txt',
}

#: The program `serve` runs, and where it is given that and the configuration.
_PROGRAM = 'serve.py'
_PROGRAM_MOUNT = '/opt/kluster'
_CONFIG_MOUNT = '/etc/iptv'

#: The bound of what iptv-api writes: a few megabytes of playlists, guide and
#: logs, which it rotates.
_OUTPUT_SIZE = '256Mi'

#: What each container asks for and is held to. A pass is mostly waiting on the
#: network, so its CPU limit bounds the few seconds it parses the guide in. What
#: `serve` measures a stream at is bounded by how fast its own CPU reads it, so
#: its limit is well above what a playback takes.
_UPDATE_RESOURCES = Resources(
    Memory(request=128, limit=512),
    Cpu(request=10, limit=1000),
    Estimate(
        'it has run on neither cluster. The same image and settings, run beside the cluster under 512 MiB and one core '
        'for a pass over 398 streams: 107 MiB anonymous when it ended, 178 MiB at its peak, and 32 CPU-seconds over '
        'five minutes'
    ),
)
_SERVE_RESOURCES = Resources(
    Memory(request=24, limit=128),
    Cpu(request=10, limit=1000),
    Estimate(
        'as it measures the streams, it has run on neither cluster. Run beside the cluster under these limits, it '
        'answered two playbacks of every declared channel in turn: 30 MiB at its peak, 21 MiB of it anonymous, and '
        '0.2 CPU-seconds for each playback'
    ),
)


class Iptv(Component, pulumi_type='kluster:apps:Iptv'):
    """iptv-api's configuration, its Deployment and its Service, in jellyfin's namespace.

    `namespace` is the namespace jellyfin's component declared and
    `namespace_name` its name as declared, which its address is made of; `image`
    is its pin.
    """

    config: k8s.core.v1.ConfigMap
    program: k8s.core.v1.ConfigMap
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service

    def __init__(
        self,
        name: str,
        *,
        namespace: ApplicationNamespace,
        namespace_name: str,
        image: ImagePin,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        # Read off the namespace, so each object in it waits for it.
        in_namespace = namespace.namespace.metadata.name
        # Both programs read their files at their start.
        self.config = immutable_config_map(
            f'{name}-config',
            namespace=in_namespace,
            data={read_as: templates.load(__name__, f'config/{file}') for read_as, file in CONFIG.items()},
            opts=self.child_opts(),
        )
        self.program = immutable_config_map(
            f'{name}-program',
            namespace=in_namespace,
            data={_PROGRAM: templates.load(__name__, _PROGRAM)},
            opts=self.child_opts(),
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=in_namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=self._pod(image, f'http://{NAME}.{namespace_name}.svc:{PORT}'),
            ),
            opts=self.child_opts(),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=in_namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='http', port=PORT, target_port='http', protocol='TCP')],
            ),
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _pod(self, image: ImagePin, address: str) -> k8s.core.v1.PodTemplateSpecArgs:
        output = k8s.core.v1.VolumeMountArgs(name='output', mount_path=_OUTPUT)
        # The channel list is made of the declaration, so it answers as long as
        # the server does, whatever became of the streams.
        channels = k8s.core.v1.HTTPGetActionArgs(path=serve.CHANNELS_PATH, port='http')
        return pod(
            at_home("measures the streams over the uplink jellyfin plays them over, the home site's"),
            labels=LABELS,
            user=USER,
            enable_service_links=False,
            containers=[
                k8s.core.v1.ContainerArgs(
                    name='update',
                    image=str(image),
                    command=['python', '-u', 'main.py'],
                    working_dir=str(_ROOT),
                    resources=_UPDATE_RESOURCES.requirements(),
                    security_context=restricted_container(),
                    volume_mounts=[
                        output,
                        # One file at a time, so the image's others stay.
                        *(
                            k8s.core.v1.VolumeMountArgs(
                                name='config', mount_path=str(_ROOT / 'config' / file), sub_path=file, read_only=True
                            )
                            for file in CONFIG
                        ),
                    ],
                ),
                k8s.core.v1.ContainerArgs(
                    name='serve',
                    image=str(image),
                    command=[
                        'python',
                        f'{_PROGRAM_MOUNT}/{_PROGRAM}',
                        f'--channels={_CONFIG_MOUNT}/{_CHANNELS}',
                        f'--output={_OUTPUT}',
                        f'--address={address}',
                        f'--port={PORT}',
                    ],
                    ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
                    readiness_probe=k8s.core.v1.ProbeArgs(http_get=channels, period_seconds=10),
                    liveness_probe=k8s.core.v1.ProbeArgs(http_get=channels, period_seconds=60),
                    resources=_SERVE_RESOURCES.requirements(),
                    security_context=restricted_container(),
                    volume_mounts=[
                        output,
                        k8s.core.v1.VolumeMountArgs(name='config', mount_path=_CONFIG_MOUNT, read_only=True),
                        k8s.core.v1.VolumeMountArgs(name='program', mount_path=_PROGRAM_MOUNT, read_only=True),
                    ],
                ),
            ],
            # What the pod reads, and hands to ffmpeg, is strangers', so it is
            # given no credential and no claim.
            volumes={
                'output': k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit=_OUTPUT_SIZE),
                'config': self.config,
                'program': self.program,
            },
        )
