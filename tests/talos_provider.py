"""The Talos provider the deploy runs, asked over the engine's own protocol, with no engine and no stack.

A provider plugin is a gRPC server the engine starts and calls, so the plugin
can be asked directly what it answers the engine. `installed` downloads the
plugin the locked `pulumiverse-talos` registers, `running` starts it, and
`Provider` makes the two calls that a node's configuration comes from: the
`Secrets` resource, whose bundle the plugin generates, and the function
`get_configuration`. Neither call reaches a node or the network.

A refused configuration is `Refused`, in the provider's own words. A plugin
that was not downloaded or did not start fails as that, and a call that ends
any other way stays the `grpc.RpcError` it is.
"""

# grpcio ships no types, so what comes from it is unknown to the checker, and
# so is what the Pulumi SDK's service stub returns through it.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import json
import os
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import grpc
import process_sessions
import scratch_projects
from google.protobuf import json_format, struct_pb2
from pulumi.runtime.proto import provider_pb2, provider_pb2_grpc

#: What the locked SDK registers with the engine: the plugin's version, and
#: the server it is published on.
REGISTERED = cast(
    'dict[str, str]', json.loads((resources.files('pulumiverse_talos') / 'pulumi-plugin.json').read_text())
)
VERSION = REGISTERED['version']

#: How long the download and its unpacking may take, and how long one call to
#: the plugin may, before either fails naming itself: stop-losses, which
#: nothing asserts on. On a workstation the install took 2 s and a call 0.1 s.
INSTALL_TIMEOUT = 240
CALL_TIMEOUT = 20
#: When a plugin still running ends by itself, in seconds. Nothing but this
#: ends one whose test process was killed outright.
LIFETIME = 900


class Refused(Exception):
    """The provider refused what it was asked, for the reason it gave."""


def installed(root: Path) -> Path:
    """The plugin's binary, downloaded with the pinned `pulumi` into a home of its own under `root`.

    The SDK names a `github://` server, which the CLI reads through GitHub's
    REST API, whose limit for a caller with no token is shared by everything
    behind one address. The same release is asked for by its download URL,
    which has no such limit.
    """
    owner = urlsplit(REGISTERED['server']).path.strip('/')
    release = f'https://github.com/{owner}/pulumi-talos/releases/download/v{VERSION}'
    env = (
        scratch_projects.scrubbed(os.environ)
        | scratch_projects.cli_directories(root)
        | {'PULUMI_SKIP_UPDATE_CHECK': 'true'}
    )
    fetched = process_sessions.run(
        ['pulumi', '--non-interactive', 'plugin', 'install', 'resource', 'talos', VERSION, '--server', release],
        env=env,
        text=True,
        timeout=INSTALL_TIMEOUT,
    )
    assert fetched.returncode == 0, (
        f'the Talos provider plugin {VERSION} was not installed from {release}, so it was asked nothing:\n'
        f'{fetched.stdout}{fetched.stderr}'
    )
    return Path(env['PULUMI_HOME']) / 'plugins' / f'resource-talos-v{VERSION}' / 'pulumi-resource-talos'


@dataclass(frozen=True)
class Provider:
    """A running plugin."""

    stub: provider_pb2_grpc.ResourceProviderStub

    def secrets(self, *, talos_version: str) -> dict[str, Any]:
        """What the plugin generates for a `Secrets` resource: the secrets bundle and the client configuration."""
        properties = struct_pb2.Struct()
        properties.update({'talosVersion': talos_version})
        created = self.stub.Create(
            provider_pb2.CreateRequest(
                urn='urn:pulumi:scratch::probe::talos:machine/secrets:Secrets::secrets', properties=properties
            ),
            timeout=CALL_TIMEOUT,
        )
        generated = json_format.MessageToDict(created.properties)
        return {name: generated[name] for name in ('machineSecrets', 'clientConfiguration')}

    def configuration(self, arguments: Mapping[str, Any]) -> str:
        """The machine configuration `get_configuration` answers `arguments` with, or `Refused`.

        `arguments` are the call's own, under the names they travel by.
        """
        args = struct_pb2.Struct()
        args.update(arguments)
        request = provider_pb2.InvokeRequest(tok='talos:machine/getConfiguration:getConfiguration', args=args)
        try:
            answer = self.stub.Invoke(request, timeout=CALL_TIMEOUT)
        except grpc.RpcError as error:
            # An error the provider's code returns carries no status of its
            # own, which gRPC reports as UNKNOWN; every other status is the
            # call's.
            if error.code() is not grpc.StatusCode.UNKNOWN:
                raise
            raise Refused(f'pulumiverse-talos {VERSION} refuses the configuration: {error.details()}') from None
        if answer.failures:
            reasons = '; '.join(str(failure.reason) for failure in answer.failures)
            raise Refused(f'pulumiverse-talos {VERSION} refuses the configuration: {reasons}')
        # `return` is the field's name, and a keyword here.
        return str(json_format.MessageToDict(getattr(answer, 'return'))['machineConfiguration'])


@contextmanager
def running(binary: Path) -> Generator[Provider]:
    """The plugin, started, and gone with the block."""
    with process_sessions.started(
        ['timeout', str(LIFETIME), str(binary)], stdout=process_sessions.PIPE, text=True
    ) as plugin:
        assert plugin.stdout is not None
        # The first line a plugin prints is the port it serves on.
        port = plugin.stdout.readline().strip()
        assert port.isdigit(), f'the Talos provider plugin {VERSION} did not start: it printed {port!r}, not a port'
        # gRPC would dial the loopback through the session's proxy, if it has one.
        with grpc.insecure_channel(f'127.0.0.1:{port}', options=[('grpc.enable_http_proxy', 0)]) as channel:
            yield Provider(provider_pb2_grpc.ResourceProviderStub(channel))
