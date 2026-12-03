"""The Talos images: pinned Image Factory schematics, and what is built from them.

Each artifact is one schematic built for one platform and architecture, its
id part of the declared state. The cloud nodes boot an OCI custom image of the
stock schematic, imported from an archive in a bucket of the stack's own
(declarative/physical.md §1); the homelab worker boots a `nocloud` disk image,
written into a libvirt volume (declarative/physical.md §3), whose schematic
carries what the host's GPU needs (physical/homelab-host.md §3). Each artifact
also names the installer the factory builds from its schematic, which the
node's configuration names as its own (declarative/physical.md §2, "Each node
names its own factory installer").

Both disk images are fetched to a file of the stack's own on the machine
running the program (`IMAGE_CACHE`), by the custom provider in
`kluster.providers.talos_factory`, which says why, and what vouches for
either file is the factory's TLS and a download that ended whole
(declarative/physical.md §1). The public factory publishes no checksum for an
artifact; its Enterprise service does (Talos v1.13, "Enterprise Image
Factory", the feature comparison).
"""

from __future__ import annotations

import abc
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import final
from urllib.parse import urlsplit

import pulumi
import pulumi_oci as oci
from pulumiverse_talos import imagefactory

from kluster import conventions
from kluster.lib import templates
from kluster.providers.oci_objects import ImageArchive
from kluster.providers.talos_factory import FactoryImage
from putils import Component, async_output, resolve

#: The package `importlib.resources` resolves this module's `templates/`
#: directory against, so the schematic document travels with the code that
#: renders it (rfc-002 §9.1).
_TEMPLATE_PACKAGE = 'kluster.components.talos'

#: The cloud nodes are ARM; the homelab worker is x86.
CLOUD_ARCHITECTURE = 'arm64'
HOMELAB_ARCHITECTURE = 'amd64'

#: Which platform's artifact each half boots: OCI's own image format, and the
#: `nocloud` variant that reads its machine configuration off a seed image
#: because there is no metadata service under libvirt.
CLOUD_PLATFORM = 'oracle'
HOMELAB_PLATFORM = 'nocloud'

#: What each schematic carries beyond stock Talos, stated by the artifact it
#: makes rather than handed down by a caller (`TalosArtifact`). The cloud
#: schematic is stock; the worker's carries, from day 0, the Arc A380's driver
#: and firmware (`siderolabs/i915`) and the path its media firmware loads
#: through (`siderolabs/mei`) (physical/homelab-host.md §3).
#:
#: Each entry is an official extension the Image Factory lists for the pinned
#: Talos version (`/version/<version>/extensions/official`). Nothing here
#: checks the spelling, and the factory refuses an unknown name only when the
#: disk image is fetched.
CLOUD_EXTENSIONS: tuple[str, ...] = ()
HOMELAB_EXTENSIONS = ('siderolabs/i915', 'siderolabs/mei')

#: The document OCI reads the cloud image's launch options and compatible
#: shapes from, packaged beside the disk image in the archive it imports.
IMAGE_METADATA_TEMPLATE = 'templates/image_metadata.json.j2'

#: Where the machine running the program keeps the factory's artifacts:
#: `IMAGE_CACHE/<project>/<stack>/<file>`, the file named by what it holds
#: (`TalosArtifact._cache_path`). The root is a constant, the same on every
#: machine, because the path is an input of the image, and a workstation and a
#: CI runner that spelled it differently would each replace the image the
#: other declared. The project and the stack keep one stack's file from
#: another's delete (style/pulumi.md, "Resources and their contents"). `/var/tmp`
#: survives a reboot, which `/tmp` does not promise.
IMAGE_CACHE = Path('/var/tmp/kluster-talos-images')


class FactoryNamedNoInstaller(ValueError):
    """The factory's answer for one schematic named no installer image.

    The type is the rule: it is the one thing this module refuses in the
    factory's answer, so a program tells the refusal apart by the type alone.
    The fields say which lookup the answer was for, and the message, built
    from them, is for a person.
    """

    def __init__(self, *, schematic_id: str, platform: str, architecture: str) -> None:
        super().__init__(
            f'the factory lookup for schematic {schematic_id} ({platform}, {architecture}) named no installer image'
        )
        self.schematic_id: str = schematic_id
        self.platform: str = platform
        self.architecture: str = architecture


class TalosArtifact(Component, abc.ABC):
    """A pinned Image Factory schematic, and where the factory serves it.

    A subclass supplies `_declare_artifact`, what is done with the disk
    image's URL, and the three facts that pick its artifact out of the
    factory's matrix: `extensions`, `platform` and `architecture`. All three
    are required and stated by the subclass, the roll even when it is empty,
    since they are what the artifact is and no caller has a second opinion
    about them (style/pulumi.md, "A census parameter has no default").

    Abstract because this class opens the parent backstop's scope and closes
    it with `register_outputs` after the subclass has declared its artifact,
    so the scope is closed exactly once; a base built directly would open a
    scope nothing closes.
    """

    def __init__(
        self,
        name: str,
        *,
        talos_version: str,
        extensions: Sequence[str],
        architecture: str,
        platform: str,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        self.talos_version = talos_version
        self.architecture = architecture
        self.platform = platform

        self.schematic = imagefactory.Schematic(
            f'{name}-schematic',
            schematic=_schematic_document(extensions),
            opts=self.child_opts(),
        )
        #: What the factory serves for this schematic, platform and
        #: architecture: looked up once, and read by both the disk image below
        #: and the installer, so the two cannot name different schematics.
        self._urls = async_output(self._factory_urls)
        #: The installer image the factory builds from this schematic for this
        #: platform: `factory.talos.dev/<platform>-installer/<schematic id>:<version>`,
        #: which carries the disk image's extensions.
        self.installer: pulumi.Output[str] = async_output(self._installer)
        self._declare_artifact(name)
        self.register_outputs({})

    @abc.abstractmethod
    def _declare_artifact(self, name: str) -> None:
        """Declare what this schematic's disk image becomes.

        Called with the schematic already declared and the component still
        open, so the resources it declares are this component's children.
        """

    async def _factory_urls(self) -> _FactoryArtifacts:
        """The factory's artifacts for this schematic, architecture and platform."""
        schematic_id = await resolve(self.schematic.id)
        urls = await resolve(
            imagefactory.get_urls_output(
                talos_version=self.talos_version,
                schematic_id=schematic_id,
                platform=self.platform,
                architecture=self.architecture,
                # Parented like every other invoke here: an invoke inherits a
                # provider only through its parent, and the Talos provider is
                # one this component carries.
                opts=pulumi.InvokeOptions(parent=self),
            )
        )
        if not urls.urls.installer:
            # The provider names an installer for every platform it names a
            # disk image for. An answer without one would render a node
            # configuration naming no installer of its own, so it is refused
            # rather than carried on.
            raise FactoryNamedNoInstaller(
                schematic_id=schematic_id, platform=self.platform, architecture=self.architecture
            )
        return _FactoryArtifacts(disk_image=urls.urls.disk_image, installer=urls.urls.installer)

    async def _disk_url(self) -> str:
        """The factory's disk image for this schematic, architecture and platform."""
        return (await resolve(self._urls)).disk_image

    async def _installer(self) -> str:
        """The factory's installer image for this schematic and platform."""
        return (await resolve(self._urls)).installer

    async def _cache_path(self, suffix: str) -> str:
        """Where this artifact lives locally: in the stack's directory under `IMAGE_CACHE`, named by what it contains.

        The Talos version, the platform, the architecture and the schematic id
        are the artifact's identity and `suffix` its format, so two schematics
        never share a file, a stack reuses an artifact it already holds, and
        nothing about when or where the program ran enters the path.
        """
        schematic_id = await resolve(self.schematic.id)
        name = f'talos-{self.talos_version}-{self.platform}-{self.architecture}-{schematic_id}'
        directory = IMAGE_CACHE / pulumi.get_project() / pulumi.get_stack()
        return str(directory / f'{name}{suffix}')


class TalosImage(TalosArtifact, pulumi_type='kluster:talos:TalosImage'):
    """One schematic and the OCI custom image built from it: the stock schematic, for OCI's image format on the cloud nodes' ARM shape.

    The image is imported from an archive of the stack's own, the path
    Talos's Oracle guide gives (declarative/physical.md §1): the factory's
    qcow2 fetched to a file, packaged with `IMAGE_METADATA_TEMPLATE`, uploaded
    to the image bucket and imported from there, in the image's compartment
    on the account `conventions.OCI_TENANCY` names.
    """

    def __init__(
        self,
        name: str,
        *,
        compartment_id: pulumi.Input[str],
        talos_version: str,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        self._compartment_id = compartment_id
        super().__init__(
            name,
            talos_version=talos_version,
            extensions=CLOUD_EXTENSIONS,
            architecture=CLOUD_ARCHITECTURE,
            platform=CLOUD_PLATFORM,
            opts=opts,
        )

    def _declare_artifact(self, name: str) -> None:
        self.artifact = FactoryImage(
            f'{name}-qcow2',
            url=async_output(self._disk_url),
            path=async_output(self._local_path),
            opts=self.child_opts(),
        )
        self.image_bucket = oci.objectstorage.Bucket(
            f'{name}-images',
            compartment_id=self._compartment_id,
            name=f'{name}-images',
            namespace=async_output(self._namespace),
            access_type='NoPublicAccess',
            opts=self.child_opts(protect=True),
        )
        image_metadata = image_metadata_document(self.talos_version)
        self.archive = ImageArchive(
            f'{name}-archive',
            path=self.artifact.path,
            # The artifact's own name, `oracle-arm64.qcow2`, which is the
            # member name of Talos's guide and stays short whatever the pin:
            # the cache file's name carries the version and the schematic.
            member=async_output(self._member),
            image_metadata=image_metadata,
            region=conventions.OCI_TENANCY.region,
            tenancy=conventions.OCI_TENANCY.tenancy_ocid,
            namespace=self.image_bucket.namespace,
            bucket=self.image_bucket.name,
            object_name=async_output(self._object_name(image_metadata)),
            opts=self.child_opts(),
        )
        self.image = oci.core.Image(
            f'{name}-image',
            compartment_id=self._compartment_id,
            display_name=async_output(self._image_name),
            # No `sourceImageType` and no launch mode: the archive's
            # `image_metadata.json` carries the launch options and the
            # compatible shapes, and the API reads no image type for an
            # archive in OCI's image format (`ImageSourceDetails`).
            image_source_details=oci.core.ImageImageSourceDetailsArgs(
                source_type='objectStorageTuple',
                namespace_name=self.archive.namespace,
                bucket_name=self.archive.bucket,
                object_name=self.archive.object_name,
            ),
            # Rebuilding an image is cheap; replacing one out from under
            # running nodes is not, so a version bump creates the new image
            # before anything stops using the old one.
            opts=self.child_opts(delete_before_replace=False),
        )

    async def _image_name(self) -> str:
        schematic_id = await resolve(self.schematic.id)
        return f'talos-{self.talos_version}-{self.architecture}-{str(schematic_id)[:12]}'

    async def _local_path(self) -> str:
        """The factory's qcow2, in the stack's directory (`_cache_path`)."""
        return await self._cache_path('.qcow2')

    async def _member(self) -> str:
        """The factory's own name for the artifact: the last segment of the URL it serves it at."""
        return PurePosixPath(urlsplit(await self._disk_url()).path).name

    async def _object_name(self, image_metadata: str) -> str:
        """The archive's name in the bucket: the artifact it packages, and a digest of the document beside it.

        The local file's name says which artifact; the digest says which
        document, so an edited document is a new object rather than the old
        one uploaded over.
        """
        local = Path(await self._local_path())
        digest = hashlib.sha256(image_metadata.encode()).hexdigest()[:12]
        return f'{local.stem}-{digest}.oci'

    async def _namespace(self) -> str:
        """The account's Object Storage namespace, which every bucket in it is named within."""
        found = await resolve(
            oci.objectstorage.get_namespace_output(
                compartment_id=self._compartment_id, opts=pulumi.InvokeOptions(parent=self)
            )
        )
        return found.namespace


class TalosNocloudImage(TalosArtifact, pulumi_type='kluster:talos:TalosNocloudImage'):
    """The worker's schematic, as the `nocloud` x86 disk image, decompressed on the machine that runs the program.

    `path` is what a libvirt volume is created from: the image alone, whose
    capacity the volume states (declarative/physical.md §3).
    """

    def __init__(
        self,
        name: str,
        *,
        talos_version: str,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(
            name,
            talos_version=talos_version,
            extensions=HOMELAB_EXTENSIONS,
            architecture=HOMELAB_ARCHITECTURE,
            platform=HOMELAB_PLATFORM,
            opts=opts,
        )

    def _declare_artifact(self, name: str) -> None:
        self.artifact = FactoryImage(
            f'{name}-nocloud',
            url=async_output(self._disk_url),
            path=async_output(self._local_path),
            opts=self.child_opts(),
        )
        #: The decompressed image, where a libvirt volume can be created from it.
        self.path: pulumi.Output[str] = self.artifact.path

    async def _local_path(self) -> str:
        """The decompressed image, in the stack's directory (`_cache_path`)."""
        return await self._cache_path('.raw')


@final
@dataclass(frozen=True)
class _FactoryArtifacts:
    """The two of the factory's artifacts for one schematic that this program uses.

    A class of its own rather than the provider's result, whose fields do not
    survive being carried through an output: what comes back is the mapping
    alone, without its attributes.
    """

    disk_image: str
    installer: str


def image_metadata_document(talos_version: str) -> str:
    """The `image_metadata.json` packaged with the cloud image, for the Talos release `talos_version` names.

    The release goes in as Talos writes it in its own guide's example, with
    no leading `v`.
    """
    return templates.render(
        _TEMPLATE_PACKAGE,
        IMAGE_METADATA_TEMPLATE,
        operating_system_version=talos_version.removeprefix('v'),
    )


def _schematic_document(extensions: Sequence[str]) -> str:
    """The factory's customization document, as YAML-shaped JSON.

    One line and no trailing newline, because a schematic's contents decide its
    id and the id names every image built from it: re-spelling the document
    would rebuild artifacts that have not changed.
    """
    return templates.render(_TEMPLATE_PACKAGE, 'templates/schematic.yaml.j2', extensions=extensions)
