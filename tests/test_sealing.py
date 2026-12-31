"""The SealedSecret channel end to end: sealed by the pinned `kubeseal`, written where the declaring stack reads it.

Sealing runs the real tool against a key pair this module generates, and the
proof that a value was sealed for the Secret its row names is opening it the
way the controller would, with `kubeseal --recovery-unseal` and the private
half: under its own name and namespace it opens, and under any other it does
not. No cluster is involved: the certificate a seal reads is the public half
of that pair here, in a file as the committed one is.

The write goes through the `pulumi` runner the package already fakes
(`fake_pulumi`), taught here the two invocations a seal makes -- a write at a
path in the clear, and a read-back that says how the value is stored -- and
once through the real CLI over a backend of the case's own, which is what
holds the arguments to what the pinned `pulumi` accepts.

The Cloudflare mint runs against the fake platform the derived rows use
(`cloudflare_api`), so the token's scope is read back as the token itself
sees it; the OCI mint, against the fake tenancy the OCI rows use
(`oci_tenancy`), so the sealed key is held to the tenancy that accepts it.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import datetime as dt
import functools
import http.server
import io
import json
import logging
import os
import traceback
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

import b2_api
import local_server
import oci_clock
import pinned_tools
import process_sessions
import pytest
from cloudflare_api import ACCOUNT_ID, FakeApi, console_seed
from committed_stack_files import StackFiles
from credentials_command_tree import named_leaves
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from fake_kubeseal import recovery_unseal, sealed_as_marked, sealed_to
from fake_pulumi import RecordedPulumi, Unanswering
from k8s_base_installation import SEALED, applied
from memory_kit import MemoryKit
from oci_conventions import with_recorded_compartment, with_tenancy_ocid
from oci_tenancy import ROOT_USER, TENANCY, Tenancy
from pulumi.runtime import rpc
from scratch_projects import cli_directories, made, scrubbed

from kluster import conventions
from kluster.lib import bundle, pulumi_cli
from kluster.lib.k8s import rendered_template
from kluster.lib.state_backend import settings
from kluster.scripts.credentials import (
    age,
    b2,
    cli,
    cloudflare,
    derived,
    devices,
    escrow,
    kdbx,
    masters,
    oci_iam,
    pki,
    pulumi_config,
    sealing,
    workstation,
)
from kluster.stacks import physical

#: Bounds one `kubeseal` call: every call here is local.
TIMEOUT = 30

#: The type token the CRD SDK declares a SealedSecret under.
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'

K8S_BASE = conventions.STACK_NAMES.k8s_base
PHYSICAL = conventions.STACK_NAMES.physical
KUBECONFIG = 'apiVersion: v1\nkind: Config\nclusters: [a-fake-cluster-nothing-reaches]\n'


@dataclass(frozen=True)
class KeyPair:
    """A sealing key pair of the module's own: the certificate a run seals to, and the key that opens it."""

    certificate: Path
    private_key: Path


@pytest.fixture(scope='module')
def kubeseal() -> str:
    """The pinned `kubeseal`, refused when it is missing rather than skipped."""
    return pinned_tools.located(sealing.KUBESEAL)


@pytest.fixture(scope='module')
def key_pair(tmp_path_factory: pytest.TempPathFactory) -> KeyPair:
    """An RSA key and a self-signed certificate over it, the shape the controller generates for itself."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'sealed-secret')])
    now = dt.datetime.now(dt.UTC)  # noqa: TID251 -- the date: `kubeseal` holds the certificate to the real one
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    directory = tmp_path_factory.mktemp('sealing-key')
    private_key = directory / 'tls.key'
    _ = private_key.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
        )
    )
    committed = directory / 'tls.crt'
    _ = committed.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return KeyPair(certificate=committed, private_key=private_key)


class Unopened(Exception):
    """`kubeseal --recovery-unseal` could not open a ciphertext with the key it was given."""


def unseal(
    kubeseal: str,
    key_pair: KeyPair,
    value: conventions.sealed.SealedValue,
    ciphertexts: Mapping[str, str],
    *,
    name: str | None = None,
    namespace: str | None = None,
    rendered: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Open `ciphertexts` as the controller would, as the SealedSecret `value` declares, or under another identity.

    The manifest carries the scope annotation `sealed_secret` writes for the
    row's scope, so what is opened is the object the stack will declare, and
    `rendered` as `sealed_value` turns it into the template's data.
    """
    name = name or value.name
    namespace = namespace or value.namespace
    annotations = {f'sealedsecrets.bitnami.com/{value.scope.value}': 'true'}
    metadata = {'name': name, 'namespace': namespace, 'annotations': annotations}
    template: dict[str, object] = {'metadata': metadata}
    if rendered is not None:
        template['data'] = rendered_template(value, rendered)
    return opened(
        kubeseal,
        key_pair,
        {'metadata': metadata, 'spec': {'encryptedData': dict(ciphertexts), 'template': template}},
    )


def opened(kubeseal: str, key_pair: KeyPair, declared: Mapping[str, object]) -> dict[str, str]:
    """The data of the Secret the controller makes of a SealedSecret whose `metadata` and `spec` are `declared`'s.

    `kubeseal --recovery-unseal` runs the controller's own `Unseal`, which
    decrypts each key and renders `spec.template.data` around the decrypted
    values, so the pinned tool -- the controller's own release
    (`sealing.KUBESEAL`) -- says what the cluster's Secret holds.
    """
    manifest = {
        'apiVersion': 'bitnami.com/v1alpha1',
        'kind': 'SealedSecret',
        'metadata': declared['metadata'],
        'spec': declared['spec'],
    }
    proc = process_sessions.run(
        [kubeseal, '--recovery-unseal', '--recovery-private-key', str(key_pair.private_key), '-o', 'json'],
        input=json.dumps(manifest),
        text=True,
        timeout=TIMEOUT,
        check=False,
    )
    if proc.returncode != 0:
        raise Unopened(proc.stderr.strip())
    data: dict[str, str] = json.loads(proc.stdout)['data']
    return {key: base64.b64decode(encoded).decode() for key, encoded in data.items()}


@dataclass
class PathPulumi(RecordedPulumi):
    """The recorded `pulumi`, taught the invocations a seal and a cluster lookup make.

    `plain` holds what was written in the clear at a path; `config`, the
    inherited store, holds what was written as a secret. `outputs` is a stack's
    state as `stack output` prints it.
    """

    plain: dict[str, str] = field(default_factory=dict[str, str])
    outputs: dict[str, object] = field(default_factory=dict[str, object])
    #: How a read-back at a path misreports what was written, for the cases
    #: about the write's own check: stored as a secret, or another value.
    misreports: Literal['secret', 'value'] | None = None

    def __call__(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        match list(args):
            case ['config', 'set', '--path', '--plaintext', path, '--stack', _]:
                self.invocations.append(list(args))
                assert stdin is not None, 'a value named no argument and came on no standard input'
                self.plain[path] = stdin
                return ''
            case ['config', 'get', '--path', path, '--json', '--stack', _]:
                self.invocations.append(list(args))
                if path in self.plain:
                    value = 'tampered' if self.misreports == 'value' else self.plain[path]
                    return json.dumps({'value': value, 'secret': self.misreports == 'secret'})
                if path in self.config:
                    return json.dumps({'value': self.config[path], 'secret': True})
                raise pulumi_config.SlotRefused(
                    f'`pulumi config get --path {path}` failed: configuration key not found'
                )
            case ['stack', 'output', '--json', '--show-secrets', '--stack', _]:
                self.invocations.append(list(args))
                return json.dumps(self.outputs)
            case _:
                return super().__call__(args, cwd=cwd, env=env, stdin=stdin)


@dataclass
class Stacks:
    """One recorded `pulumi` per stack, each opened the way a `credentials` run opens it."""

    runners: dict[str, PathPulumi] = field(default_factory=dict[str, PathPulumi])

    def runner(self, name: str) -> PathPulumi:
        return self.runners.setdefault(name, PathPulumi())

    def open(self, name: str) -> pulumi_config.Stack:
        # Each stack picks its own passphrase out of one environment, `physical`
        # its own, as in a run that holds the kit.
        environment = pulumi_config.BackendEnvironment(
            passphrase=lambda: 'the-stack-passphrase', physical=lambda: 'the-physical-passphrase'
        )
        return pulumi_config.Stack(
            name=name, directory=pulumi_config.project_dir(), environment=environment, run=self.runner(name)
        )


@pytest.fixture
def stacks() -> Stacks:
    """`k8s-base` and `physical` both exist, as they do by the time anything is sealed."""
    found = Stacks()
    found.runner(K8S_BASE).stacks.append(K8S_BASE)
    found.runner(PHYSICAL).stacks.append(PHYSICAL)
    return found


@pytest.fixture(scope='module')
def locked_kit(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A kit file nothing has unlocked, so a command that reaches into it asks for its password."""
    return kdbx.KdbxStore.create(tmp_path_factory.mktemp('locked-kit') / 'kit.kdbx', 'kit-password').path


@pytest.fixture
def sealer(kubeseal: str, key_pair: KeyPair, stacks: Stacks) -> sealing.Sealer:
    """A sealer over the module's certificate and the recorded stacks, running the real tool."""
    _ = kubeseal
    return sealing.Sealer(certificate=key_pair.certificate, open_stack=stacks.open)


def written(stacks: Stacks, value: conventions.sealed.SealedValue) -> dict[str, str]:
    """What the seal left at `value`'s paths in its stack, by data key."""
    plain = stacks.runner(value.stack).plain
    return {key: plain[value.path(key)] for key in value.keys if value.path(key) in plain}


# -- sealing ------------------------------------------------------------------


#: The writer keys a repository Secret carries under its claim's name, which
#: open under any name in their namespace (below); every other value is strict,
#: the etcd snapshots' writer key among them.
NAMESPACE_WRITER_KEYS = {
    value.name: value for value in (*conventions.sealed.NAMESPACE_WRITER_KEYS, conventions.sealed.ARCHIVE_WRITER_KEY)
}
STRICT = {name: value for name, value in conventions.sealed.VALUES.items() if name not in NAMESPACE_WRITER_KEYS}


@pytest.mark.parametrize('value', STRICT.values(), ids=STRICT)
def test_a_sealed_value_opens_under_its_name_and_namespace_and_under_no_other(
    value: conventions.sealed.SealedValue, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair
) -> None:
    data = {key: f'the {key} of {value.name}' for key in value.keys}

    ciphertexts = sealer.seal(value, data)

    # Opened as the controller opens the SealedSecret the stack declares from
    # the row: the plaintext comes back, under that name and namespace alone.
    # Strict scope binds both into the ciphertext, so a value copied into
    # another object -- by a hand, or by a row renamed on one side -- is
    # ciphertext nothing opens.
    assert unseal(kubeseal, key_pair, value, ciphertexts) == data
    with pytest.raises(Unopened):
        _ = unseal(kubeseal, key_pair, value, ciphertexts, name=f'{value.name}-other')
    with pytest.raises(Unopened):
        _ = unseal(kubeseal, key_pair, value, ciphertexts, namespace=f'{value.namespace}-other')


@pytest.mark.parametrize('value', NAMESPACE_WRITER_KEYS.values(), ids=NAMESPACE_WRITER_KEYS)
def test_a_writer_key_opens_under_any_name_in_its_namespace_and_in_no_other_namespace(
    value: conventions.sealed.SealedValue, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair
) -> None:
    data = {key: f'the {key} of {value.name}' for key in value.keys}

    ciphertexts = sealer.seal(value, data)

    # Every repository Secret of the namespace carries the one ciphertext
    # under the claim's own name, which no seal could have known.
    assert unseal(kubeseal, key_pair, value, ciphertexts, name='a-claim') == data
    assert unseal(kubeseal, key_pair, value, ciphertexts, name='another-claim') == data
    with pytest.raises(Unopened):
        _ = unseal(kubeseal, key_pair, value, ciphertexts, name='a-claim', namespace=f'{value.namespace}-other')


def test_a_seal_refuses_data_whose_keys_are_not_the_rows(sealer: sealing.Sealer) -> None:
    value = conventions.sealed.DNS01_TOKEN

    with pytest.raises(pulumi_config.SlotRefused, match=value.name):
        _ = sealer.seal(value, {f'not-{key}': 'a-value' for key in value.keys})


# -- writing ------------------------------------------------------------------


def test_the_ciphertext_is_written_in_the_clear_at_its_rows_path_in_its_rows_stack(stacks: Stacks) -> None:
    value = conventions.sealed.BGP_PASSWORD
    sealer = sealing.Sealer(open_stack=stacks.open, run=sealed_as_marked)

    sealer.deliver(value, {'password': 'a-password'})

    # The program reads the row's path out of the row's stack, without
    # decrypting it: anywhere else is a value nothing reads, and stored as a
    # secret it is a second layer of encryption for no reader.
    runner = stacks.runner(value.stack)
    assert runner.plain == {value.path('password'): 'AgB-sealed-a-password'}
    assert runner.config == {}
    assert not [args for args in runner.invocations if '--secret' in args]
    assert stacks.runner(PHYSICAL).plain == {}


@pytest.mark.parametrize('misreports', ['secret', 'value'], ids=['stored as a secret', 'another value'])
def test_a_write_that_does_not_read_back_as_written_and_as_plain_is_refused(
    stacks: Stacks, misreports: Literal['secret', 'value']
) -> None:
    # The write's own check: a sealed value is read without decryption, so one
    # stored as a secret is in the wrong channel even though it reads back
    # equal, and one that reads back as anything else was not delivered.
    stacks.runner(K8S_BASE).misreports = misreports
    sealer = sealing.Sealer(open_stack=stacks.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        sealer.deliver(conventions.sealed.BGP_PASSWORD, {'password': 'a-password'})


def test_a_seal_into_a_stack_that_does_not_exist_is_refused_before_anything_is_sealed(stacks: Stacks) -> None:
    sealed: list[str] = []

    def recording(args: Sequence[str], *, stdin: str | None) -> str:
        sealed.append(' '.join(args))
        return sealed_as_marked(args, stdin=stdin)

    stacks.runner(K8S_BASE).stacks.clear()
    sealer = sealing.Sealer(open_stack=stacks.open, run=recording)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = sealer.stack(conventions.sealed.DNS01_TOKEN)
    assert stacks.runner(K8S_BASE).stacks == []
    assert sealed == []


#: What `kubeseal --raw` prints, in shape: base64 long enough that the CLI takes it for a secret.
SHAPED_LIKE_A_SEAL = 'AgB' + 'A' * 96


def shaped_like_kubeseal(args: Sequence[str], *, stdin: str | None) -> str:
    _ = args, stdin
    return SHAPED_LIKE_A_SEAL


#: The bound the real-CLI case below runs under. Each `pulumi` command it
#: starts goes through `pulumi_cli.run_pulumi`, bounded by `pulumi_cli.TIMEOUT`,
#: so the case's own bound sits above that rather than at the suite's, and a
#: stalled command is refused by the runner, naming it and that bound
#: (testing.md §8). A row took 0.4 to 0.5 s
#: under the suite's four workers, and 2.5 s on a loaded machine. A
#: stop-loss; nothing asserts on elapsed time.
REAL_CLI_CASE_TIMEOUT = 2 * pulumi_cli.TIMEOUT


@pytest.mark.timeout(REAL_CLI_CASE_TIMEOUT)
def test_the_write_is_held_to_what_the_real_cli_accepts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A row lands in the clear under `sealedSecrets`, by its name and then by its data key, as the CLI stores it.

    Read back as the program reads it, the whole structured key at once, so a
    path the CLI splits somewhere the row did not mean is a value the program
    cannot find, whatever the path's own read-back says. The row is one of
    several data keys, each written beside those before it, and some with a dot
    in them, where the CLI splits a path that is not quoted; one builder makes
    every row's path (`conventions.sealed.config_path`).
    `pulumi config set` also refuses a value that looks like a secret unless
    told which channel it takes.
    """
    (value, *_) = [
        it for it in conventions.sealed.VALUES.values() if len(it.keys) > 1 and any('.' in key for key in it.keys)
    ]
    pinned_tools.require('pulumi')
    project = tmp_path / 'project'
    project.mkdir()
    _ = (project / 'Pulumi.yaml').write_text('name: sealing-probe\nruntime: python\n')
    state = tmp_path / 'state'
    state.mkdir()
    # The CLI's environment is the stack's overlaid on the caller's, so
    # everything of the caller's that `scrubbed` does not keep is taken out
    # first: beside that, the CLI sees only what this case sets (testing.md §8).
    for name in set(os.environ) - set(scrubbed(os.environ)):
        monkeypatch.delenv(name)
    for variable, directory in cli_directories(tmp_path).items():
        monkeypatch.setenv(variable, directory)
    monkeypatch.setenv('PULUMI_SKIP_UPDATE_CHECK', 'true')
    environment = pulumi_config.BackendEnvironment(
        passphrase=lambda: 'probe-passphrase', url=state.as_uri(), physical=lambda: 'probe-physical-passphrase'
    )
    stack = pulumi_config.Stack(name=value.stack, directory=project, environment=environment)
    _ = made(stack)
    sealer = sealing.Sealer(open_stack=lambda _name: stack, run=shaped_like_kubeseal)

    sealer.deliver(value, dict.fromkeys(value.keys, 'a-value'))

    committed = (project / f'Pulumi.{value.stack}.yaml').read_text()
    assert f'sealing-probe:{conventions.sealed.CONFIG_KEY}:' in committed
    assert 'secure:' not in committed
    printed = json.loads(
        pulumi_config.run_pulumi(
            ['config', 'get', conventions.sealed.CONFIG_KEY, '--json', '--stack', value.stack],
            cwd=project,
            env=os.environ | stack.env,
            stdin=None,
        )
    )
    held = json.loads(printed['value'])
    assert held == {value.name: dict.fromkeys(value.keys, SHAPED_LIKE_A_SEAL)}


# -- the cluster --------------------------------------------------------------


def test_a_physical_stack_that_exports_no_kubeconfig_has_no_cluster(stacks: Stacks) -> None:
    with pytest.raises(pulumi_config.SlotRefused):
        _ = sealing.cluster_kubeconfig(stacks.open(PHYSICAL))

    stacks.runner(PHYSICAL).stacks.clear()
    with pytest.raises(pulumi_config.SlotRefused):
        _ = sealing.cluster_kubeconfig(stacks.open(PHYSICAL))


def test_a_kubeconfig_left_as_the_unknown_sentinel_is_refused(stacks: Stacks) -> None:
    stacks.runner(PHYSICAL).outputs[conventions.PHYSICAL_OUTPUTS.kubeconfig] = rpc.UNKNOWN

    with pytest.raises(pulumi_config.SlotRefused):
        _ = sealing.cluster_kubeconfig(stacks.open(PHYSICAL))


# -- the DNS-01 mint ----------------------------------------------------------


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    fake = FakeApi()
    monkeypatch.setattr(cloudflare.requests, 'get', fake.get)
    monkeypatch.setattr(cloudflare.requests, 'request', fake.request)
    for name in conventions.ALL_ZONES:
        _ = fake.add_zone(name)
    monkeypatch.setattr(conventions, 'CLOUDFLARE_ACCOUNT', conventions.CloudflareAccount(account_id=ACCOUNT_ID))
    return fake


@pytest.fixture
def kit(api: FakeApi) -> kdbx.KdbxStore:
    store = MemoryKit()
    _ = cloudflare.adopt_seed(token=console_seed(api), seeds=store, seed_entry=derived.CLOUDFLARE_SEED_ENTRY)
    return store


def _dns01_live(api: FakeApi) -> list[str]:
    return [str(token['id']) for token in api.tokens.values() if token['name'] == cloudflare.DNS01.name]


def _public_route(zone: str) -> conventions.routes.Exposure:
    """An exposure of one public name, in one zone."""
    return conventions.routes.Exposure(
        routes=(conventions.routes.Route(host='www', internet=conventions.routes.PROXIED, zones=(zone,)),)
    )


def test_the_dns01_token_is_scoped_to_the_served_zones_and_sealed_for_the_issuer(
    api: FakeApi,
    kit: kdbx.KdbxStore,
    sealer: sealing.Sealer,
    stacks: Stacks,
    kubeseal: str,
    key_pair: KeyPair,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # One route, in one zone of several: the census this case reads is the
    # one it sets up, so a route added elsewhere is not its premise.
    monkeypatch.setattr(conventions.routes, 'EXPOSURES', {'www': _public_route(conventions.ZONE_PRIMARY)})
    value = conventions.sealed.DNS01_TOKEN

    token_id = derived.cloudflare_dns01(kit, sealer=sealer)

    # The token is what the issuer's Secret opens to, and it sees exactly the
    # zones the cluster issues a certificate for: the derivation `k8s-base`
    # declares its certificates from, not every zone the installation holds.
    (token,) = unseal(kubeseal, key_pair, value, written(stacks, value)).values()
    assert _dns01_live(api) == [token_id]
    assert api.values[token] == token_id
    scoped = {zone.name for zone in cloudflare.Session.authorize(token).zones()}
    assert scoped == set(conventions.routes.served_zones())
    assert scoped < set(conventions.ALL_ZONES)


def test_a_route_in_another_zone_widens_the_dns01_token_to_it(
    api: FakeApi,
    kit: kdbx.KdbxStore,
    sealer: sealing.Sealer,
    stacks: Stacks,
    kubeseal: str,
    key_pair: KeyPair,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second = next(zone for zone in conventions.ALL_ZONES if zone != conventions.ZONE_PRIMARY)
    monkeypatch.setattr(conventions.routes, 'EXPOSURES', {'www': _public_route(second)})
    value = conventions.sealed.DNS01_TOKEN

    _ = derived.cloudflare_dns01(kit, sealer=sealer)

    # The census as it stands when the mint runs, so a row added in a new zone
    # is a wider token on the next run of this command.
    (token,) = unseal(kubeseal, key_pair, value, written(stacks, value)).values()
    scoped = {zone.name for zone in cloudflare.Session.authorize(token).zones()}
    assert scoped == {conventions.ZONE_PRIMARY, second}


def test_the_dns01_mint_refuses_a_scope_with_no_zone_before_anything_is_minted(
    api: FakeApi, kit: kdbx.KdbxStore, sealer: sealing.Sealer, stacks: Stacks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conventions.routes, 'served_zones', lambda: ())

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.cloudflare_dns01(kit, sealer=sealer)
    assert _dns01_live(api) == []
    assert written(stacks, conventions.sealed.DNS01_TOKEN) == {}


def test_the_dns01_mint_refuses_a_missing_declaring_stack_before_anything_is_minted(
    api: FakeApi, kit: kdbx.KdbxStore, sealer: sealing.Sealer, stacks: Stacks
) -> None:
    stacks.runner(K8S_BASE).stacks.clear()

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.cloudflare_dns01(kit, sealer=sealer)
    assert _dns01_live(api) == []


def test_rotating_the_dns01_token_retires_the_one_it_replaces(
    api: FakeApi, kit: kdbx.KdbxStore, sealer: sealing.Sealer
) -> None:
    first = derived.cloudflare_dns01(kit, sealer=sealer)

    second = derived.cloudflare_dns01(kit, sealer=sealer)

    assert second != first
    assert _dns01_live(api) == [second]


# -- the metrics reader's mint ------------------------------------------------


@pytest.fixture
def tenancy(monkeypatch: pytest.MonkeyPatch) -> Tenancy:
    """The fake account as the one `conventions` records, with `physical`'s compartment recorded and held.

    The state an installation is in by the time anything is sealed: `physical`
    has been minted for, so its compartment exists under the OCID the census
    records. The waits for a key to propagate run on the simulated clock.
    """
    _ = oci_clock.install(monkeypatch)
    with_tenancy_ocid(monkeypatch, TENANCY)
    held = Tenancy()
    held.identity.hold(with_recorded_compartment(monkeypatch, conventions.PHYSICAL, 'ocid1.compartment.oc1..physical'))
    return held


@pytest.fixture
def oci_kit(tenancy: Tenancy) -> kdbx.KdbxStore:
    """A kit holding the OCI seed, created the way a bring-up creates it."""
    store = MemoryKit()
    root = masters.Credential(
        root=masters.ROOTS[masters.OCI],
        values={
            masters.OCI_TENANCY: TENANCY,
            masters.OCI_USER: ROOT_USER,
            masters.OCI_PRIVATE_KEY: oci_iam.generate_key().private_pem,
        },
    )
    _ = oci_iam.create_seed(root=root, seeds=store, seed_entry=derived.OCI_SEED_ENTRY, connect=tenancy)
    return store


def _reader_keys(tenancy: Tenancy) -> list[str]:
    """The fingerprints the reader's user holds, or none while there is no such user."""
    name = oci_iam.Identity.name_for(oci_iam.METRICS_READER)
    users = [user.id for user in tenancy.identity.users.values() if user.name == name]
    return [key for user in users for key in tenancy.identity.keys.get(user, [])]


def test_the_metrics_reader_is_sealed_for_the_pull_in_monitoring_and_signs_as_the_reader(
    tenancy: Tenancy, oci_kit: kdbx.KdbxStore, sealer: sealing.Sealer, stacks: Stacks, kubeseal: str, key_pair: KeyPair
) -> None:
    value = conventions.sealed.OCI_METRICS

    user = derived.oci_metrics(oci_kit, sealer=sealer, connect=tenancy)

    # Written into `k8s-base`'s configuration, the stack that declares the
    # monitoring namespace's Secrets, and opening there under the row's name:
    # what comes out is a signing configuration the tenancy accepts, as the
    # reader's own user, with the fingerprint of the key beside it.
    assert written(stacks, value).keys() == set(value.keys)
    opened = unseal(kubeseal, key_pair, value, written(stacks, value), namespace=conventions.MONITORING_NAMESPACE)
    assert opened['user'] == user
    assert opened['fingerprint'] == oci_iam.fingerprint(opened['key_content'])
    assert _reader_keys(tenancy) == [opened['fingerprint']]
    session = oci_iam.Iam.authorize(TENANCY, opened['user'], opened['key_content'], connect=tenancy)
    assert session.key_fingerprints(opened['user']) == [opened['fingerprint']]


def test_the_metrics_reader_mint_refuses_a_missing_declaring_stack_before_anything_is_minted(
    tenancy: Tenancy, oci_kit: kdbx.KdbxStore, sealer: sealing.Sealer, stacks: Stacks
) -> None:
    stacks.runner(K8S_BASE).stacks.clear()

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.oci_metrics(oci_kit, sealer=sealer, connect=tenancy)
    assert _reader_keys(tenancy) == []


def test_a_metrics_reader_seal_that_fails_leaves_the_key_already_sealed_live(
    tenancy: Tenancy, oci_kit: kdbx.KdbxStore, stacks: Stacks
) -> None:
    sealer = sealing.Sealer(open_stack=stacks.open, run=sealed_as_marked)
    _ = derived.oci_metrics(oci_kit, sealer=sealer, connect=tenancy)
    (live,) = _reader_keys(tenancy)
    stacks.runner(K8S_BASE).misreports = 'value'

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.oci_metrics(oci_kit, sealer=sealer, connect=tenancy)

    # The key the cluster holds is retired only once its successor is written,
    # so a write that does not take leaves it standing beside the new one.
    held = _reader_keys(tenancy)
    assert live in held
    assert len(held) == 2


def test_rotating_the_metrics_reader_retires_the_key_it_replaces(
    tenancy: Tenancy, oci_kit: kdbx.KdbxStore, stacks: Stacks
) -> None:
    sealer = sealing.Sealer(open_stack=stacks.open, run=sealed_as_marked)
    _ = derived.oci_metrics(oci_kit, sealer=sealer, connect=tenancy)
    (first,) = _reader_keys(tenancy)

    _ = derived.oci_metrics(oci_kit, sealer=sealer, connect=tenancy)

    (second,) = _reader_keys(tenancy)
    assert second != first


def test_the_address_reader_is_sealed_in_monitoring_under_its_own_row_and_signs_as_its_own_user(
    tenancy: Tenancy,
    oci_kit: kdbx.KdbxStore,
    sealer: sealing.Sealer,
    stacks: Stacks,
    kubeseal: str,
    key_pair: KeyPair,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value = conventions.sealed.OCI_ADDRESS_READER
    tenancy.identity.hold(
        with_recorded_compartment(monkeypatch, conventions.STATE_BACKEND, 'ocid1.compartment.oc1..state-backend')
    )

    user = derived.oci_address_reader(oci_kit, sealer=sealer, connect=tenancy)

    # The metrics reader's path, under the address reader's own row and user:
    # the ciphertext opens under that row's name in the monitoring namespace,
    # as a signing configuration the tenancy accepts for the user the mint
    # converged, and the metrics reader holds no key from it.
    assert written(stacks, value).keys() == set(value.keys)
    opened = unseal(kubeseal, key_pair, value, written(stacks, value), namespace=conventions.MONITORING_NAMESPACE)
    name = oci_iam.Identity.name_for(oci_iam.ADDRESS_READER)
    assert opened['user'] == user == next(it.id for it in tenancy.identity.users.values() if it.name == name)
    assert opened['fingerprint'] == oci_iam.fingerprint(opened['key_content'])
    assert tenancy.identity.keys[user] == [opened['fingerprint']]
    assert _reader_keys(tenancy) == []
    session = oci_iam.Iam.authorize(TENANCY, opened['user'], opened['key_content'], connect=tenancy)
    assert session.key_fingerprints(opened['user']) == [opened['fingerprint']]


# -- the dump freshness key's mint ----------------------------------------------

FRESHNESS = conventions.sealed.B2_FRESHNESS_DUMPS


@pytest.fixture
def b2_account(monkeypatch: pytest.MonkeyPatch) -> b2_api.FakeApi:
    """The fake B2 account as the one `conventions` records, holding the bucket the appliance dumps into.

    The state an installation is in by the time the key is minted: the
    `state-backend` stack has declared its bucket, which the mint looks up.
    """
    api = b2_api.FakeApi()
    monkeypatch.setattr(b2.requests, 'get', api.get)
    monkeypatch.setattr(b2.requests, 'post', api.post)
    monkeypatch.setattr(
        conventions,
        'B2_ACCOUNT',
        conventions.B2Account(region=conventions.B2_ACCOUNT.region, account_id=b2_api.ACCOUNT_ID),
    )
    api.buckets['bucket-dumps'] = {
        'bucketId': 'bucket-dumps',
        'bucketName': settings.B2_BUCKET,
        'bucketType': 'allPrivate',
        'lifecycleRules': [],
    }
    return api


@pytest.fixture
def b2_kit(b2_account: b2_api.FakeApi) -> kdbx.KdbxStore:
    """A kit holding the B2 seed, created the way a bring-up creates it."""
    store = MemoryKit()
    root = masters.Credential(
        root=masters.ROOTS['b2'], values={'account-id': b2_account.master.key_id, 'key': b2_account.master.secret}
    )
    _ = b2.create_seed(root=root, seeds=store, seed_entry=derived.B2_SEED_ENTRY)
    return store


def test_the_freshness_key_is_sealed_for_the_check_in_monitoring_as_the_minted_key(
    b2_account: b2_api.FakeApi,
    b2_kit: kdbx.KdbxStore,
    sealer: sealing.Sealer,
    stacks: Stacks,
    kubeseal: str,
    key_pair: KeyPair,
) -> None:
    key_id = derived.b2_freshness_dumps(b2_kit, sealer=sealer)

    # Written into `k8s-base`'s configuration, the stack that declares the
    # monitoring namespace's Secrets, and opening there under the row's name
    # as the key the account now lists under the role: its two halves under
    # the fields the bucket scripts authorize a key from.
    assert written(stacks, FRESHNESS).keys() == set(FRESHNESS.keys)
    opened = unseal(
        kubeseal, key_pair, FRESHNESS, written(stacks, FRESHNESS), namespace=conventions.MONITORING_NAMESPACE
    )
    assert opened == {'AWS_ACCESS_KEY_ID': key_id, 'AWS_SECRET_ACCESS_KEY': b2_account.keys[key_id].secret}
    assert b2_account.named(b2.FRESHNESS_DUMPS_NAME) == [key_id]


def test_the_freshness_mint_refuses_a_missing_declaring_stack_before_anything_is_minted(
    b2_account: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, sealer: sealing.Sealer, stacks: Stacks
) -> None:
    stacks.runner(K8S_BASE).stacks.clear()

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_freshness_dumps(b2_kit, sealer=sealer)
    assert b2_account.named(b2.FRESHNESS_DUMPS_NAME) == []


def test_a_freshness_write_that_fails_leaves_the_key_the_check_holds_live(
    b2_account: b2_api.FakeApi, b2_kit: kdbx.KdbxStore, stacks: Stacks
) -> None:
    sealer = sealing.Sealer(open_stack=stacks.open, run=sealed_as_marked)
    live = derived.b2_freshness_dumps(b2_kit, sealer=sealer)
    stacks.runner(K8S_BASE).misreports = 'value'

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_freshness_dumps(b2_kit, sealer=sealer)

    # The stack did not take the new key: the key the cluster's check holds
    # is retired only once the ciphertext is written, so it stands beside the
    # new one.
    held = b2_account.named(b2.FRESHNESS_DUMPS_NAME)
    assert live in held
    assert len(held) == 2


# -- the rows made by hand ----------------------------------------------------


BGP = devices.DEVICES[devices.BGP]


def test_the_session_password_is_recorded_for_the_gateway_and_sealed_for_the_worker(
    stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair, tmp_path: Path
) -> None:
    secret = tmp_path / 'password'
    _ = secret.write_text('a-drawn-password\n')

    _ = devices.deliver(BGP, stack=stacks.open(BGP.stack), given={'password': str(secret)}, sealer=sealer)

    # One value, both ends of the session: a config secret of the stack that
    # writes the gateway's end, and the worker's end sealed for Cilium.
    assert stacks.runner(PHYSICAL).config == {physical.GATEWAY_BGP_PASSWORD: 'a-drawn-password'}
    value = conventions.sealed.BGP_PASSWORD
    assert unseal(kubeseal, key_pair, value, written(stacks, value)) == {'password': 'a-drawn-password'}


def test_a_record_with_nothing_to_seal_the_workers_end_with_leaves_the_gateways_unwritten(
    stacks: Stacks, tmp_path: Path
) -> None:
    secret = tmp_path / 'password'
    _ = secret.write_text('a-drawn-password\n')

    with pytest.raises(kdbx.KdbxError):
        _ = devices.deliver(BGP, stack=stacks.open(BGP.stack), given={'password': str(secret)}, sealer=None)

    assert stacks.runner(PHYSICAL).config == {}


def test_a_seal_that_fails_leaves_the_gateways_end_unwritten(stacks: Stacks, tmp_path: Path) -> None:
    secret = tmp_path / 'password'
    _ = secret.write_text('a-drawn-password\n')

    def refusing(args: Sequence[str], *, stdin: str | None) -> str:
        _ = args, stdin
        raise pulumi_config.SlotRefused('kubeseal refused: a certificate it cannot use')

    sealer = sealing.Sealer(open_stack=stacks.open, run=refusing)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = devices.deliver(BGP, stack=stacks.open(BGP.stack), given={'password': str(secret)}, sealer=sealer)
    # The two ends are one value: a gateway configured with a password the
    # worker never received is a session down until somebody notices.
    assert stacks.runner(PHYSICAL).config == {}


def test_a_record_whose_declaring_stack_does_not_exist_writes_neither_end(
    stacks: Stacks, sealer: sealing.Sealer, tmp_path: Path
) -> None:
    secret = tmp_path / 'password'
    _ = secret.write_text('a-drawn-password\n')
    stacks.runner(K8S_BASE).stacks.clear()

    with pytest.raises(pulumi_config.SlotRefused):
        _ = devices.deliver(BGP, stack=stacks.open(BGP.stack), given={'password': str(secret)}, sealer=sealer)
    # Refused before the gateway's end is written, for the reason a refused
    # seal is: the two ends are one value.
    assert stacks.runner(PHYSICAL).config == {}


def test_seal_writes_the_worker_s_copy_of_what_the_gateway_s_stack_holds(
    stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair
) -> None:
    stacks.runner(PHYSICAL).config[physical.GATEWAY_BGP_PASSWORD] = 'the-recorded-password'

    devices.seal(BGP, stack=stacks.open(BGP.stack), sealer=sealer)

    value = conventions.sealed.BGP_PASSWORD
    assert unseal(kubeseal, key_pair, value, written(stacks, value)) == {'password': 'the-recorded-password'}


def test_seal_before_the_password_is_recorded_names_the_command_that_records_it(
    stacks: Stacks, sealer: sealing.Sealer
) -> None:
    with pytest.raises(pulumi_config.SlotRefused) as refused:
        devices.seal(BGP, stack=stacks.open(BGP.stack), sealer=sealer)
    assert ('derived', devices.BGP, 'record') in named_leaves(str(refused.value))
    assert written(stacks, conventions.sealed.BGP_PASSWORD) == {}


def test_seal_before_the_declaring_stack_exists_is_refused_and_writes_nothing(stacks: Stacks) -> None:
    stacks.runner(PHYSICAL).config[physical.GATEWAY_BGP_PASSWORD] = 'the-recorded-password'
    stacks.runner(K8S_BASE).stacks.clear()
    sealer = sealing.Sealer(open_stack=stacks.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        devices.seal(BGP, stack=stacks.open(BGP.stack), sealer=sealer)

    assert written(stacks, conventions.sealed.BGP_PASSWORD) == {}


def unopened(name: str) -> pulumi_config.Stack:
    """A sealer's way to its declaring stack that must never be taken: nothing was read to write there."""
    raise AssertionError(f'a seal whose value was never read opened the {name} stack to write it')


def unsealed(args: Sequence[str], *, stdin: str | None) -> str:
    """A `kubeseal` that must never be run: nothing was read to seal."""
    raise AssertionError(f'a seal whose value was never read ran kubeseal {" ".join(args)}')


@pytest.fixture
def unreached() -> sealing.Sealer:
    """The sealer the cases about a refused read hand `seal`: reaching it at all fails the case, so a read that went through cannot pass for one refused."""
    return sealing.Sealer(open_stack=unopened, run=unsealed)


def test_seal_against_a_state_backend_that_does_not_answer_is_not_told_the_password_is_missing(
    unreached: sealing.Sealer,
) -> None:
    """A backend that does not answer has said nothing about the password, so the read's own refusal travels.

    Told it is missing, the operator would draw and record a new password
    while the gateway still holds the old one; what they need is the backend,
    which the read's refusal names.
    """
    runner = Unanswering()
    slot = pulumi_config.Stack(
        name=BGP.stack,
        directory=pulumi_config.project_dir(),
        environment=pulumi_config.BackendEnvironment(physical=lambda: 'the-physical-passphrase'),
        run=runner,
    )

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        devices.seal(BGP, stack=slot, sealer=unreached)

    assert refused.value is runner.refusals[0]


def test_seal_of_a_password_the_stack_holds_but_cannot_be_read_is_not_told_it_is_missing(
    stacks: Stacks, unreached: sealing.Sealer
) -> None:
    """The stack lists the key, so whatever the read was refused for, the password is not absent."""
    stacks.runner(PHYSICAL).undecryptable.add(physical.GATEWAY_BGP_PASSWORD)

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        devices.seal(BGP, stack=stacks.open(BGP.stack), sealer=unreached)

    # The read's own refusal, unchanged, rather than one that says it is missing.
    with pytest.raises(pulumi_config.SlotRefused) as read:
        _ = stacks.open(BGP.stack).get(physical.GATEWAY_BGP_PASSWORD)
    assert str(refused.value) == str(read.value)
    assert written(stacks, conventions.sealed.BGP_PASSWORD) == {}


(WEBHOOK,) = [row for row in devices.SEALED_RECORDS.values() if row.sealed == conventions.sealed.ALERT_WEBHOOK]

#: A webhook id the shape Home Assistant's automation editor draws one in: the
#: automation's slug, a hyphen, and 24 characters of URL-safe base64.
WEBHOOK_ID = 'alertmanager-intake-q2_Zx-9VbN4kLmP0aRtYw7Hs'

#: Where Home Assistant takes a webhook's `POST`, before the id
#: (`URL_WEBHOOK_PATH` in its `webhook` component).
WEBHOOK_PATH = '/api/webhook/'


def _webhook_id_file(tmp_path: Path, content: str) -> Path:
    path = tmp_path / 'webhook-id'
    _ = path.write_text(f'{content}\n')
    return path


def test_alertmanagers_webhook_id_is_sealed_and_written_nowhere_else(
    stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair, tmp_path: Path
) -> None:
    devices.record_sealed(WEBHOOK, sealer=sealer, given={'webhook-id': str(_webhook_id_file(tmp_path, WEBHOOK_ID))})

    value = conventions.sealed.ALERT_WEBHOOK
    assert unseal(kubeseal, key_pair, value, written(stacks, value)) == {'id': WEBHOOK_ID}
    assert all(not runner.config for runner in stacks.runners.values())


@pytest.mark.parametrize(
    'pasted',
    [
        f'http://{conventions.HOME_ASSISTANT.v4}:{conventions.HOME_ASSISTANT_PORT}{WEBHOOK_PATH}{WEBHOOK_ID}',
        f'{WEBHOOK_PATH}{WEBHOOK_ID}',
        f'{WEBHOOK_ID} {WEBHOOK_ID}',
    ],
    ids=['whole-url', 'path-and-id', 'two-words'],
)
def test_a_value_that_is_not_a_webhook_id_is_refused_before_anything_is_sealed(
    pasted: str,
    stacks: Stacks,
    recorded: tuple[sealing.Sealer, RecordedKubeseal],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A URL pasted where the id belongs is refused, and the refusal never prints what was pasted.

    Sealed, the URL would land in the path of the URL the cluster composes
    around it, and every alert would post to a webhook that does not exist.
    """
    sealer, run = recorded

    with (
        caplog.at_level(logging.DEBUG),
        pytest.raises(pulumi_config.SlotRefused) as refused,
    ):
        devices.record_sealed(WEBHOOK, sealer=sealer, given={'webhook-id': str(_webhook_id_file(tmp_path, pasted))})

    assert not run.seals()
    assert written(stacks, conventions.sealed.ALERT_WEBHOOK) == {}
    assert WEBHOOK_ID not in str(refused.value)
    assert WEBHOOK_ID not in caplog.text


@pytest.mark.asyncio
async def test_the_recorded_webhook_id_opens_as_the_url_at_home_assistants_address_wherever_that_is(
    stacks: Stacks,
    sealer: sealing.Sealer,
    kubeseal: str,
    key_pair: KeyPair,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recorded once, the id opens in the cluster as the URL at the address `HOME_ASSISTANT` holds, whatever it holds.

    The SealedSecret the `k8s-base` program declares from the recorded
    ciphertext is opened as the controller opens it, with Home Assistant at
    an address it is not at. Moving Home Assistant
    moves the URL the Secret holds and leaves the ciphertext as it was: the
    address is the program's, and only the id is sealed.
    """
    devices.record_sealed(WEBHOOK, sealer=sealer, given={'webhook-id': str(_webhook_id_file(tmp_path, WEBHOOK_ID))})
    value = conventions.sealed.ALERT_WEBHOOK
    ciphertexts = written(stacks, value)
    here = conventions.HOME_ASSISTANT
    moved = dataclasses.replace(here, v4=next(host for host in here.network.v4.hosts() if host != here.v4))

    monkeypatch.setattr(conventions, 'HOME_ASSISTANT', moved)
    run = await applied(sealed={**SEALED, value.name: ciphertexts})
    (declared,) = [
        it.inputs for it in run.monitor.of_type(SEALED_SECRET) if it.inputs['metadata']['name'] == value.name
    ]

    assert declared['spec']['encryptedData'] == ciphertexts
    assert opened(kubeseal, key_pair, declared) == {
        'id': WEBHOOK_ID,
        'url': f'http://{moved.v4}:{conventions.HOME_ASSISTANT_PORT}{WEBHOOK_PATH}{WEBHOOK_ID}',
    }


#: Forms whose literal text holds braces beside the field, as a configuration
#: file would: a lone `{` and a `{{` before it, a shell-style `${...}`, a JSON
#: object, a quote and a backslash, and a character outside the Basic
#: Multilingual Plane, which the literal's escaping has to carry too: JSON's
#: ASCII escape would write it as a surrogate pair, which Go refuses.
BRACED_FORMS = {
    'brace-before': 'x{{{id}',
    'double-brace-before': 'a{{{{b/{id}',
    'shell': '${{{id}}}',
    'json': '{{"token": "{id}"}}',
    'non-bmp': '😀 {{{id}',
    'quote-and-backslash': 'say "\\{{" {id}',
}


@pytest.mark.parametrize('form', BRACED_FORMS.values(), ids=BRACED_FORMS)
def test_a_rendered_form_opens_with_its_literal_braces_as_written(
    form: str, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair
) -> None:
    """The controller renders the literal text of a form as written, beside the decrypted value, whatever braces it holds.

    Opened through the pinned controller's own `Unseal`: copied into the Go
    template unquoted, a brace beside the field's action would be parsed as
    part of it, and the controller would refuse the whole SealedSecret.
    """
    value = conventions.sealed.ALERT_WEBHOOK
    ciphertexts = sealer.seal(value, {'id': WEBHOOK_ID})

    assert unseal(kubeseal, key_pair, value, ciphertexts, rendered={'conf': form}) == {
        'id': WEBHOOK_ID,
        'conf': form.format(id=WEBHOOK_ID),
    }


# -- the mail relay's DKIM key --------------------------------------------------

(DKIM,) = [row for row in devices.SEALED_RECORDS.values() if row.sealed == conventions.sealed.DKIM_EXIM]
APPS = conventions.STACK_NAMES.apps


#: How a PEM private key is encoded: PKCS#1, which cert-manager writes unless a
#: `Certificate` asks otherwise and the legacy one does not, and PKCS#8.
ENCODINGS = {
    'pkcs1': serialization.PrivateFormat.TraditionalOpenSSL,
    'pkcs8': serialization.PrivateFormat.PKCS8,
}


def _dkim_key(encoding: serialization.PrivateFormat = ENCODINGS['pkcs1']) -> tuple[str, str]:
    """A DKIM key pair generated here: the private half as PEM, and the TXT record that would publish it.

    PKCS#1 unless asked otherwise, because that is what the legacy Secret holds.
    """
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, encoding, serialization.NoEncryption()).decode()
    der = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return pem, f'v=DKIM1; k=rsa; p={base64.b64encode(der).decode()}'


def _published_as(txt: str) -> devices.SealedRecord:
    """The row as it is, but checked against `txt` rather than the key the mail zones really publish."""
    return dataclasses.replace(DKIM, verify=devices.matches_published_dkim(txt, key='tls.key'))


def _piped(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    """Standard input as a pipe carrying `text`, the way the command's printed pipeline hands it the key."""
    monkeypatch.setattr('sys.stdin', io.StringIO(text))


def _body(pem: str) -> list[str]:
    """The lines of a PEM that are the key itself: any one of them found anywhere is a leak."""
    return [line for line in pem.splitlines() if line and not line.startswith('-----')]


@dataclass
class RecordedKubeseal:
    """The pinned `kubeseal`, run as the sealer runs it, with every call's arguments and standard input kept."""

    calls: list[tuple[list[str], str | None]] = field(default_factory=list[tuple[list[str], str | None]])

    def __call__(self, args: Sequence[str], *, stdin: str | None) -> str:
        self.calls.append((list(args), stdin))
        return sealing.run_kubeseal(args, stdin=stdin)

    def seals(self) -> list[tuple[list[str], str | None]]:
        """The calls that sealed a value, as opposed to opening one."""
        return [(args, stdin) for args, stdin in self.calls if '--raw' in args]


@pytest.fixture
def recorded(kubeseal: str, key_pair: KeyPair, stacks: Stacks) -> tuple[sealing.Sealer, RecordedKubeseal]:
    """A sealer over the module's certificate whose every `kubeseal` call is kept."""
    _ = kubeseal
    run = RecordedKubeseal()
    return sealing.Sealer(certificate=key_pair.certificate, open_stack=stacks.open, run=run), run


@pytest.fixture
def apps(stacks: Stacks) -> PathPulumi:
    """`apps` exists, as it does by the time exim's key is carried."""
    runner = stacks.runner(APPS)
    runner.stacks.append(APPS)
    return runner


def test_a_dkim_key_the_mail_zones_do_not_publish_is_refused_before_anything_is_sealed(
    stacks: Stacks,
    recorded: tuple[sealing.Sealer, RecordedKubeseal],
    apps: PathPulumi,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The row as shipped, against `DKIM_K8S`: a key generated here is not the published one."""
    sealer, run = recorded
    pem, _ = _dkim_key()
    key = tmp_path / 'tls.key'
    _ = key.write_text(pem)

    with (
        caplog.at_level(logging.DEBUG),
        pytest.raises(pulumi_config.SlotRefused) as refused,
    ):
        devices.record_sealed(DKIM, sealer=sealer, given={'key': str(key)})

    assert not run.seals()
    assert written(stacks, conventions.sealed.DKIM_EXIM) == {}
    assert not apps.plain and not apps.config
    assert not any(line in str(refused.value) or line in caplog.text for line in _body(pem))


def test_the_dkim_key_is_written_nowhere_but_its_ciphertext(
    stacks: Stacks,
    recorded: tuple[sealing.Sealer, RecordedKubeseal],
    apps: PathPulumi,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Taken on a pipe, as the printed pipeline hands it over: it leaves only as `kubeseal`'s standard input.

    No log line, no output, no stack value, no argument of any `pulumi` or
    `kubeseal` call holds a line of it, and `kubeseal` reads it from its
    standard input rather than from a file something wrote it into.
    """
    sealer, run = recorded
    pem, txt = _dkim_key()
    _piped(monkeypatch, pem)

    with caplog.at_level(logging.DEBUG):
        devices.record_sealed(_published_as(txt), sealer=sealer, given={'key': None})

    out, err = capsys.readouterr()
    held = [
        *out.splitlines(),
        *err.splitlines(),
        caplog.text,
        *(json.dumps(runner.config) for runner in stacks.runners.values()),
        *(json.dumps(runner.plain) for runner in stacks.runners.values()),
        *(json.dumps(runner.invocations) for runner in stacks.runners.values()),
        *(json.dumps(args) for args, _ in run.calls),
    ]
    assert written(stacks, conventions.sealed.DKIM_EXIM)
    assert not [line for line in _body(pem) if any(line in text for text in held)]
    assert run.seals()
    assert all('--from-file=/dev/stdin' in args and stdin == pem.strip() for args, stdin in run.seals())


@pytest.mark.parametrize('encoding', ENCODINGS.values(), ids=ENCODINGS)
def test_the_dkim_key_is_sealed_at_its_path_for_exims_secret_and_read_back(
    stacks: Stacks,
    sealer: sealing.Sealer,
    kubeseal: str,
    key_pair: KeyPair,
    apps: PathPulumi,
    tmp_path: Path,
    encoding: serialization.PrivateFormat,
) -> None:
    pem, txt = _dkim_key(encoding)
    key = tmp_path / 'tls.key'
    _ = key.write_text(pem)

    devices.record_sealed(_published_as(txt), sealer=sealer, given={'key': str(key)})

    value = conventions.sealed.DKIM_EXIM
    assert set(apps.plain) == {value.path('tls.key')}
    assert unseal(kubeseal, key_pair, value, written(stacks, value)) == {'tls.key': pem.strip()}

    apps.misreports = 'value'
    with pytest.raises(pulumi_config.SlotRefused):
        devices.record_sealed(_published_as(txt), sealer=sealer, given={'key': str(key)})


@pytest.mark.usefixtures('apps')
@pytest.mark.parametrize('given', [None, devices.STDIN], ids=['no flag', '--key-file -'])
def test_a_dkim_key_is_never_taken_at_a_terminal(
    monkeypatch: pytest.MonkeyPatch, sealer: sealing.Sealer, given: str | None
) -> None:
    """A terminal would echo it, and a prompt would cut it at its first line: named as `-` or not named at all."""

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr('sys.stdin', Terminal('-----BEGIN PRIVATE KEY-----\n'))

    with pytest.raises(kdbx.KdbxError):
        devices.record_sealed(DKIM, sealer=sealer, given={'key': given})


# -- Grafana's client ------------------------------------------------------------

(GRAFANA,) = [row for row in devices.SEALED_RECORDS.values() if row.sealed == conventions.sealed.GRAFANA_CLIENT]

#: A client identifier and secret of the shapes the portal registers: an
#: identifier and a long random secret, neither of which appears anywhere
#: in the run's output.
CLIENT = {'oauth_client_id': 'a-grafana-client-identifier', 'oauth_client_secret': 'q3Zr8-tWm2_Lx9VbN4kLmP0aRtYw7HsE'}


def _secret_data(data: Mapping[str, str]) -> str:
    """`data` as `kubectl get secret -o jsonpath='{.data}'` prints a Secret holding it: each value in base64."""
    return json.dumps({key: base64.b64encode(value.encode()).decode() for key, value in data.items()})


def test_grafanas_client_is_sealed_from_the_piped_secret_data_at_its_paths_and_read_back(
    stacks: Stacks,
    recorded: tuple[sealing.Sealer, RecordedKubeseal],
    kubeseal: str,
    key_pair: KeyPair,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Both keys, piped together as the printed pipeline hands them over, each sealed for Grafana's Secret.

    The ciphertexts open under the row's name and namespace to the values the
    legacy Secret held, decoded; nothing else is written, and neither value
    reaches the output, the log, a stack or an argument of any call.
    """
    sealer, run = recorded
    _piped(monkeypatch, _secret_data(CLIENT))

    with caplog.at_level(logging.DEBUG):
        devices.record_sealed(GRAFANA, sealer=sealer, given={'data': None})

    value = conventions.sealed.GRAFANA_CLIENT
    runner = stacks.runner(value.stack)
    assert set(runner.plain) == {value.path(key) for key in value.keys}
    assert unseal(kubeseal, key_pair, value, written(stacks, value)) == CLIENT
    assert all(not each.config for each in stacks.runners.values())
    out, err = capsys.readouterr()
    held = [
        out,
        err,
        caplog.text,
        *(json.dumps(each.invocations) for each in stacks.runners.values()),
        *(json.dumps(args) for args, _ in run.calls),
    ]
    assert not [secret for secret in CLIENT.values() if any(secret in text for text in held)]

    runner.misreports = 'value'
    _piped(monkeypatch, _secret_data(CLIENT))
    with pytest.raises(pulumi_config.SlotRefused):
        devices.record_sealed(GRAFANA, sealer=sealer, given={'data': None})


#: Piped data that must not be sealed: a key that decodes to nothing, one of
#: the two keys alone, a key the row does not carry beside them, a value that
#: is not base64, and something that is not a Secret's data at all.
REFUSED_DATA = {
    'an-empty-secret': _secret_data({**CLIENT, 'oauth_client_secret': ''}),
    'the-identifier-alone': _secret_data({'oauth_client_id': CLIENT['oauth_client_id']}),
    'a-third-key': _secret_data({**CLIENT, 'admin-password': 'not-this-rows'}),
    'not-base64': json.dumps(
        {**json.loads(_secret_data(CLIENT)), 'oauth_client_secret': CLIENT['oauth_client_secret']}
    ),
    'not-json': f'{CLIENT["oauth_client_id"]}\n{CLIENT["oauth_client_secret"]}\n',
}


@pytest.mark.parametrize('piped', REFUSED_DATA.values(), ids=REFUSED_DATA)
def test_grafanas_client_is_refused_unless_both_keys_carry_a_value_and_nothing_is_sealed(
    piped: str,
    stacks: Stacks,
    recorded: tuple[sealing.Sealer, RecordedKubeseal],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Refused before `kubeseal` seals anything, and the refusal names neither value."""
    sealer, run = recorded
    _piped(monkeypatch, piped)

    with caplog.at_level(logging.DEBUG), pytest.raises(pulumi_config.SlotRefused) as refused:
        devices.record_sealed(GRAFANA, sealer=sealer, given={'data': None})

    assert not run.seals()
    assert written(stacks, conventions.sealed.GRAFANA_CLIENT) == {}
    assert not [secret for secret in CLIENT.values() if secret in str(refused.value) or secret in caplog.text]


# -- the runners' registration token -----------------------------------------------

(RUNNERS,) = [row for row in devices.SEALED_RECORDS.values() if row.sealed == conventions.sealed.RUNNER_REGISTRATION]

#: A fine-grained token, of the form GitHub gives one.
RUNNERS_TOKEN = 'github_pat_11ABCDEFG0q3Zr8tWm2Lx9_VbN4kLmP0aRtYw7HsE5c'


def test_the_runners_token_piped_in_opens_as_the_key_the_controller_reads(
    stacks: Stacks,
    apps: PathPulumi,
    sealer: sealing.Sealer,
    kubeseal: str,
    key_pair: KeyPair,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The controller reads a token under GitHub's name for it, and a Secret under any other registers nothing."""
    assert apps.stacks
    _piped(monkeypatch, f'{RUNNERS_TOKEN}\n')
    devices.record_sealed(RUNNERS, sealer=sealer, given={'token': None})

    value = conventions.sealed.RUNNER_REGISTRATION
    assert unseal(kubeseal, key_pair, value, written(stacks, value)) == {'github_token': RUNNERS_TOKEN}


@pytest.mark.parametrize(
    'piped',
    [
        'ghp_q3Zr8tWm2Lx9VbN4kLmP0aRtYw7HsE5cJ1dG',
        base64.b64encode(RUNNERS_TOKEN.encode()).decode(),
        f'{RUNNERS_TOKEN} {RUNNERS_TOKEN}',
        'ghs_AnAppsTokenOfOneHour',
    ],
    ids=['a-classic-token', 'still-in-base64', 'two-words', 'an-apps-token'],
)
def test_what_is_no_fine_grained_token_is_refused_before_anything_is_sealed(
    piped: str,
    stacks: Stacks,
    apps: PathPulumi,
    recorded: tuple[sealing.Sealer, RecordedKubeseal],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Sealed, a classic token would reach every repository of the account, and the rest would register no runner.

    The refusal never prints what was piped in.
    """
    assert apps.stacks
    sealer, run = recorded
    _piped(monkeypatch, piped)

    with caplog.at_level(logging.DEBUG), pytest.raises(pulumi_config.SlotRefused) as refused:
        devices.record_sealed(RUNNERS, sealer=sealer, given={'token': None})

    assert not run.seals()
    assert written(stacks, conventions.sealed.RUNNER_REGISTRATION) == {}
    assert piped not in str(refused.value)
    assert piped not in caplog.text


# -- Authelia's storage key ---------------------------------------------------

STORAGE_KEY = conventions.sealed.AUTHELIA_STORAGE_KEY
STORAGE_LABEL = escrow.AUTHELIA_STORAGE_KEY
STORAGE_ROW = derived.AUTHELIA_STORAGE_KEY_ROW


@pytest.fixture
def vault(tmp_path: Path) -> escrow.Vault:
    """An escrow of the case's own, under a recovery key in a kit of the case's own, with the pinned `age`."""
    pinned_tools.require(*pinned_tools.AGE)
    kit, registry = MemoryKit(), escrow.Registry.open(tmp_path / 'escrow')
    _ = escrow.init(kit, registry)
    return escrow.Vault.open(kit, registry)


def _storage_key(n: int) -> str:
    """A key Authelia would accept, one per `n`, so two generations are told apart."""
    return f'storage-key-{n}-'.ljust(32, 'x')


def _no_kit() -> escrow.Vault:
    raise AssertionError('the run opened the kit')


def test_seal_hands_the_sealer_the_escrowed_key_for_the_rows_secret_at_its_path(
    stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair, apps: PathPulumi, vault: escrow.Vault
) -> None:
    """What lands is the escrowed key, bound to the Secret the server reads.

    Opened as the controller opens the row's SealedSecret, and under no other
    name, since the row is strict.
    """
    _ = escrow.adopt(vault, STORAGE_LABEL, _storage_key(1))

    assert derived.authelia_storage_key_seal(lambda: vault, registry=vault.registry, sealer=sealer) == 1

    (key,) = STORAGE_KEY.keys
    assert set(apps.plain) == {STORAGE_KEY.path(key)}
    assert not apps.config
    ciphertexts = written(stacks, STORAGE_KEY)
    assert unseal(kubeseal, key_pair, STORAGE_KEY, ciphertexts) == {key: _storage_key(1)}
    with pytest.raises(Unopened):
        _ = unseal(kubeseal, key_pair, STORAGE_KEY, ciphertexts, name='authelia')


def test_seal_with_nothing_escrowed_refuses_naming_generate_and_writes_nothing(
    stacks: Stacks, recorded: tuple[sealing.Sealer, RecordedKubeseal], apps: PathPulumi, vault: escrow.Vault
) -> None:
    sealer, run = recorded

    with pytest.raises(escrow.EscrowError) as refused:
        _ = derived.authelia_storage_key_seal(_no_kit, registry=vault.registry, sealer=sealer)

    assert named_leaves(str(refused.value)) == [('derived', STORAGE_ROW, 'generate')]
    assert not run.seals()
    assert written(stacks, STORAGE_KEY) == {}
    assert not apps.plain and not apps.config


@pytest.mark.parametrize('named', [None, 3], ids=['none-named', 'one-not-held'])
def test_seal_with_two_generations_escrowed_takes_neither_unless_one_of_them_is_named(
    recorded: tuple[sealing.Sealer, RecordedKubeseal], apps: PathPulumi, vault: escrow.Vault, named: int | None
) -> None:
    """The newest can be a key the database is not under, so nothing is taken for the operator's word."""
    sealer, run = recorded
    for n in (1, 2):
        _ = escrow.adopt(vault, STORAGE_LABEL, _storage_key(n))

    with pytest.raises(escrow.EscrowError):
        _ = derived.authelia_storage_key_seal(_no_kit, registry=vault.registry, sealer=sealer, generation=named)

    assert not run.seals()
    assert not apps.plain and not apps.config


@pytest.mark.usefixtures('apps')
@pytest.mark.parametrize('named', [1, 2])
def test_seal_seals_the_generation_it_is_given(
    stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair, vault: escrow.Vault, named: int
) -> None:
    """The newest as the step that replaces the key, and the earlier one to go back, or over a backup from before."""
    for n in (1, 2):
        _ = escrow.adopt(vault, STORAGE_LABEL, _storage_key(n))

    assert (
        derived.authelia_storage_key_seal(lambda: vault, registry=vault.registry, sealer=sealer, generation=named)
        == named
    )

    (key,) = STORAGE_KEY.keys
    assert unseal(kubeseal, key_pair, STORAGE_KEY, written(stacks, STORAGE_KEY)) == {key: _storage_key(named)}


def test_seal_into_an_apps_stack_that_does_not_exist_refuses_before_the_kit_is_opened(
    recorded: tuple[sealing.Sealer, RecordedKubeseal], vault: escrow.Vault
) -> None:
    sealer, _ = recorded
    _ = escrow.adopt(vault, STORAGE_LABEL, _storage_key(1))

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.authelia_storage_key_seal(_no_kit, registry=vault.registry, sealer=sealer)


@dataclass(frozen=True)
class StorageKeyCheckout:
    """A checkout, its escrow and a kit, for the row's commands run through the command line."""

    project: Path
    vault: escrow.Vault
    kit: Path
    monkeypatch: pytest.MonkeyPatch

    def configured(self, *, sealed: bool) -> None:
        """`apps`'s configuration, which holds another row's sealed value, with one of this key where `sealed`."""
        values = [conventions.sealed.QBITTORRENT_API_KEY, *([STORAGE_KEY] if sealed else [])]
        _stack_files(
            self.project, {STORAGE_KEY.stack: {value.name: dict.fromkeys(value.keys, 'AgB-sealed') for value in values}}
        )

    def generate(self, *options: str, opens_kit: bool = False) -> int:
        """`generate`'s exit status; a run that opens the kit where `opens_kit` does not say so fails the case."""
        return self._run('generate', *options, opens_kit=opens_kit)

    def seal(self, sealer: sealing.Sealer, *options: str) -> int:
        """`seal`'s exit status, with `sealer` in place of the one a run makes for itself."""

        def given(**_kwargs: object) -> sealing.Sealer:
            return sealer

        self.monkeypatch.setattr(sealing, 'Sealer', given)
        return self._run('seal', *options, opens_kit=True)

    def _run(self, *command: str, opens_kit: bool) -> int:
        def opened(
            _cls: type[escrow.Vault], _kit: kdbx.KdbxStore, _registry: escrow.Registry | None = None
        ) -> escrow.Vault:
            return self.vault if opens_kit else _no_kit()

        self.monkeypatch.setattr(escrow.Vault, 'open', classmethod(opened))
        self.monkeypatch.setattr(pulumi_config, 'project_dir', lambda: self.project)
        argv = ['--kdbx', str(self.kit), '--escrow', str(self.vault.registry.root)]
        return cli.main([*argv, 'derived', STORAGE_ROW, *command])

    def generations(self) -> list[int]:
        return self.vault.registry.generations(STORAGE_LABEL)


@pytest.fixture
def storage_checkout(
    vault: escrow.Vault, locked_kit: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> StorageKeyCheckout:
    return StorageKeyCheckout(project=tmp_path, vault=vault, kit=locked_kit, monkeypatch=monkeypatch)


def test_generate_draws_the_first_storage_key_beside_other_rows_sealed_values(
    storage_checkout: StorageKeyCheckout,
) -> None:
    """A first install: `apps`'s configuration holds what other rows sealed by then, and none of it is this key."""
    storage_checkout.configured(sealed=False)

    assert storage_checkout.generate(opens_kit=True) == 0

    assert storage_checkout.generations() == [escrow.FIRST]


def test_generate_leaves_a_storage_key_drawn_before_an_install_stopped(storage_checkout: StorageKeyCheckout) -> None:
    storage_checkout.configured(sealed=False)
    _ = escrow.adopt(storage_checkout.vault, STORAGE_LABEL, _storage_key(1))

    assert storage_checkout.generate() == 0

    assert storage_checkout.generations() == [escrow.FIRST]


@pytest.mark.parametrize('escrowed', [True, False], ids=['escrowed', 'escrow-lost'])
def test_generate_draws_no_storage_key_while_the_configuration_holds_one_sealed(
    storage_checkout: StorageKeyCheckout, caplog: pytest.LogCaptureFixture, *, escrowed: bool
) -> None:
    """A database may stand under the sealed key, so none is drawn, and the refusal names what is there to go on with."""
    storage_checkout.configured(sealed=True)
    if escrowed:
        _ = escrow.adopt(storage_checkout.vault, STORAGE_LABEL, _storage_key(1))
    before = storage_checkout.generations()

    assert storage_checkout.generate() == 1

    assert storage_checkout.generations() == before
    if escrowed:
        assert named_leaves(caplog.text) == [('derived', STORAGE_ROW, 'seal'), ('derived', STORAGE_ROW, 'generate')]
    else:
        assert str(storage_checkout.vault.registry.path(STORAGE_LABEL, escrow.FIRST)) in caplog.text


def test_generate_asked_to_rotate_files_the_next_storage_key_and_keeps_the_earlier_one(
    storage_checkout: StorageKeyCheckout,
) -> None:
    """The one way to a second generation; the first stays, for the backups taken under it."""
    storage_checkout.configured(sealed=True)
    _ = escrow.adopt(storage_checkout.vault, STORAGE_LABEL, _storage_key(1))

    assert storage_checkout.generate('--rotate', opens_kit=True) == 0

    assert storage_checkout.generations() == [1, 2]
    assert storage_checkout.vault.recover(STORAGE_LABEL, 1) == _storage_key(1)


def test_generate_asked_to_rotate_a_storage_key_the_escrow_lacks_draws_none(
    storage_checkout: StorageKeyCheckout,
) -> None:
    storage_checkout.configured(sealed=True)

    assert storage_checkout.generate('--rotate') == 1

    assert storage_checkout.generations() == []


@pytest.mark.usefixtures('apps')
def test_the_seal_command_seals_the_generation_its_option_names(
    storage_checkout: StorageKeyCheckout, stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair
) -> None:
    """Typed in the middle of a replacement, with the portal down until the named one is sealed."""
    for n in (1, 2):
        _ = escrow.adopt(storage_checkout.vault, STORAGE_LABEL, _storage_key(n))

    assert storage_checkout.seal(sealer, '--generation', '1') == 0

    (key,) = STORAGE_KEY.keys
    assert unseal(kubeseal, key_pair, STORAGE_KEY, written(stacks, STORAGE_KEY)) == {key: _storage_key(1)}


# -- the trigger App's key ----------------------------------------------------


def test_the_trigger_key_is_sealed_for_its_own_secret_as_it_is_recorded_and_from_the_escrow(
    stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair, vault: escrow.Vault
) -> None:
    """`record` files the key as the trigger App's and seals it in that run; `seal` then seals the newest on file.

    What is sealed of an App key, and what is refused, is one function for
    every such key, whose cases are `tests/test_escrow.py`'s.
    """
    value = conventions.sealed.GITHUB_TRIGGER_KEY
    (data_key,) = value.keys
    first, second = pki.generate_ca_key(), pki.generate_ca_key()

    assert derived.github_trigger_key_seal(vault, sealer=sealer, recorded=first) == 1
    assert set(stacks.runner(K8S_BASE).plain) == {value.path(data_key)}
    assert unseal(kubeseal, key_pair, value, written(stacks, value)) == {data_key: first}

    _ = escrow.record(vault, escrow.TRIGGER_KEY, second)
    assert derived.github_trigger_key_seal(vault, sealer=sealer) == 2
    assert unseal(kubeseal, key_pair, value, written(stacks, value)) == {data_key: second}


# -- the writer keys ----------------------------------------------------------

BACKUP_KEYS = conventions.PHYSICAL_OUTPUTS.backup_keys

#: Every writer key `physical` mints, by its scope, as the stack's state
#: carries it: each half named after its scope and its half. The etcd
#: snapshots' first, then the census's in its order, each namespace's families
#: sorted, as the seal walks them.
EXPORTED = {
    scope: {'id': f'{scope}-id', 'secret': f'{scope}-secret'}
    for scope in (
        conventions.ETCD_SCOPE,
        *(
            conventions.writer_scope(namespace, family)
            for namespace, families in conventions.BACKED_NAMESPACES.items()
            for family in sorted(families)
        ),
    )
}

#: Every writer key the seal writes, by the scope `physical` exports it under.
WRITER_ROWS = {
    conventions.ETCD_SCOPE: conventions.sealed.ETCD_WRITER_KEY,
    **{
        conventions.writer_scope(namespace, family): conventions.sealed.writer_key(namespace, family)
        for namespace, families in conventions.BACKED_NAMESPACES.items()
        for family in families
    },
}

#: The etcd snapshots' read-only key, as the stack's state carries it beside
#: the writer keys.
READER_EXPORTED = {
    conventions.ETCD_READER_SCOPE: {
        'id': f'{conventions.ETCD_READER_SCOPE}-id',
        'secret': f'{conventions.ETCD_READER_SCOPE}-secret',
    }
}

#: Every stack a bucket key is sealed into: the one that declares what reads
#: it, by its row.
DECLARING = sorted(
    {value.stack for value in (*WRITER_ROWS.values(), *conventions.sealed.READER_KEYS_BY_SCOPE.values())}
)


def nothing_written(stacks: Stacks) -> bool:
    """Whether no stack a bucket key is sealed into holds anything in the clear."""
    return not any(stacks.runner(stack).plain for stack in DECLARING)


@dataclass
class StatePulumi(PathPulumi):
    """`physical`'s recorded `pulumi`, whose state opens under that stack's own passphrase and no other."""

    def __call__(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        if list(args[:2]) == ['stack', 'output'] and env.get('PULUMI_CONFIG_PASSPHRASE') != 'the-physical-passphrase':
            raise pulumi_config.SlotRefused('`pulumi stack output` failed: error: incorrect passphrase')
        return super().__call__(args, cwd=cwd, env=env, stdin=stdin)


@pytest.fixture
def backed(stacks: Stacks) -> Stacks:
    """`apps` exists beside the two, and `physical`'s state exports every key the bucket carries.

    Every writer key the census names, and the etcd snapshots' reader beside
    them, as `physical` exports them all under one output.
    """
    stacks.runners[PHYSICAL] = StatePulumi(stacks=[PHYSICAL], outputs={BACKUP_KEYS: EXPORTED | READER_EXPORTED})
    stacks.runner(APPS).stacks.append(APPS)
    return stacks


def test_every_writer_key_is_sealed_out_of_physicals_state_in_the_clear_at_its_rows_path(backed: Stacks) -> None:
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    sealed = derived.b2_writer_seal(sealer=sealer)

    # Read under `physical`'s own passphrase, which the recorded state alone
    # opens, and written as plain values, never as secrets, into the stack each
    # row names: `apps` for an application's namespace, `k8s-base` for the
    # platform's. Each half under the variable a mover reads it from: restic's
    # S3 backend, `vmbackup`'s and `talos-backup`'s, take the key's id as
    # `AWS_ACCESS_KEY_ID` and the key itself as `AWS_SECRET_ACCESS_KEY`.
    expected: dict[str, dict[str, str]] = {}
    for scope, row in WRITER_ROWS.items():
        held = expected.setdefault(row.stack, {})
        held[row.path('AWS_ACCESS_KEY_ID')] = f'AgB-sealed-{scope}-id'
        held[row.path('AWS_SECRET_ACCESS_KEY')] = f'AgB-sealed-{scope}-secret'
    for stack, held in expected.items():
        runner = backed.runner(stack)
        assert runner.plain == held, stack
        assert runner.config == {}, stack
        assert not [args for args in runner.invocations if '--secret' in args], stack
    assert backed.runner(PHYSICAL).plain == {}
    assert sorted(sealed) == sorted(value.name for value in WRITER_ROWS.values())


def test_the_etcd_snapshots_key_is_sealed_alone_into_k8s_base_without_any_other_key_exported(backed: Stacks) -> None:
    """The sitting that seals the cluster's own values seals this key before any namespace backs up.

    `physical` exports nothing else here, so a seal that read every key
    would refuse; and nothing but this key's path is written.
    """
    backed.runner(PHYSICAL).outputs = {BACKUP_KEYS: {conventions.ETCD_SCOPE: EXPORTED[conventions.ETCD_SCOPE]}}
    row = conventions.sealed.ETCD_WRITER_KEY
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    sealed = derived.b2_writer_seal(sealer=sealer, only=row.name)

    assert sealed == [row.name]
    assert backed.runner(row.stack).plain == {
        row.path('AWS_ACCESS_KEY_ID'): f'AgB-sealed-{conventions.ETCD_SCOPE}-id',
        row.path('AWS_SECRET_ACCESS_KEY'): f'AgB-sealed-{conventions.ETCD_SCOPE}-secret',
    }
    assert all(not backed.runner(stack).plain for stack in DECLARING if stack != row.stack)


def test_the_etcd_snapshots_key_physical_does_not_export_refuses_its_seal_before_anything_is_written(
    backed: Stacks,
) -> None:
    backed.runner(PHYSICAL).outputs = {
        BACKUP_KEYS: {scope: key for scope, key in EXPORTED.items() if scope != conventions.ETCD_SCOPE}
    }
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_writer_seal(sealer=sealer, only=conventions.sealed.ETCD_WRITER_KEY.name)

    assert nothing_written(backed)


def test_an_only_that_names_no_writer_key_refuses_before_physical_is_read(backed: Stacks) -> None:
    # The alert webhook is a sealed value of `k8s-base`, and no writer key.
    name = conventions.sealed.ALERT_WEBHOOK.name
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_writer_seal(sealer=sealer, only=name)

    assert not [args for args in backed.runner(PHYSICAL).invocations if args[:2] == ['stack', 'output']]
    assert nothing_written(backed)


def test_a_writer_key_physical_does_not_export_refuses_the_seal_before_anything_is_written(backed: Stacks) -> None:
    # The last the census names, so a seal that wrote each key as it read it
    # would have written every other one first.
    missing = list(EXPORTED)[-1]
    backed.runner(PHYSICAL).outputs = {BACKUP_KEYS: {scope: key for scope, key in EXPORTED.items() if scope != missing}}
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_writer_seal(sealer=sealer)

    assert nothing_written(backed)


@pytest.mark.parametrize(
    'exported',
    [{'secret': 'a-secret'}, {'id': '', 'secret': 'a-secret'}, {'id': None, 'secret': 'a-secret'}],
    ids=['absent', 'empty', 'not a string'],
)
def test_a_writer_key_half_that_is_not_a_key_half_refuses_the_seal_before_anything_is_written(
    backed: Stacks, exported: dict[str, object]
) -> None:
    # Sealed as it came, a missing half would put the text `None`, or
    # nothing, in a repository Secret, which the first backup finds.
    scope = list(EXPORTED)[-1]
    backed.runner(PHYSICAL).outputs = {BACKUP_KEYS: EXPORTED | {scope: exported}}
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_writer_seal(sealer=sealer)

    assert nothing_written(backed)


def test_a_writer_key_left_as_the_unknown_sentinel_is_refused(backed: Stacks) -> None:
    scope = next(iter(EXPORTED))
    backed.runner(PHYSICAL).outputs = {BACKUP_KEYS: EXPORTED | {scope: {'id': rpc.UNKNOWN, 'secret': rpc.UNKNOWN}}}
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_writer_seal(sealer=sealer)

    assert nothing_written(backed)


@pytest.mark.parametrize('stack', DECLARING)
def test_a_writer_key_seal_into_a_stack_that_does_not_exist_reads_nothing_of_physical(
    backed: Stacks, stack: str
) -> None:
    backed.runner(stack).stacks.clear()
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_writer_seal(sealer=sealer)

    assert not [args for args in backed.runner(PHYSICAL).invocations if args[:2] == ['stack', 'output']]


# -- the read-only keys -------------------------------------------------------

READER = conventions.sealed.ETCD_READER_KEY


def test_the_etcd_snapshots_reader_is_sealed_out_of_physicals_state_for_its_one_secret(
    stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair
) -> None:
    """The key `physical` exports under the reader's scope is what the reader's Secret opens to, under its name alone.

    Sealed by the real tool and opened as the controller opens the
    SealedSecret its row declares, so what reaches the cluster is the pair
    the stack minted, under the fields the bucket scripts authorize from.
    `physical` exports no writer key here, so a seal that also read those
    would refuse.
    """
    exported = {'id': 'the-reader-key-id', 'secret': 'the-reader-key'}
    stacks.runners[PHYSICAL] = StatePulumi(
        stacks=[PHYSICAL], outputs={BACKUP_KEYS: {conventions.ETCD_READER_SCOPE: exported}}
    )

    sealed = derived.b2_reader_seal(sealer=sealer)

    assert sealed == [READER.name]
    ciphertexts = written(stacks, READER)
    opened_as = {field: exported[half] for field, half in derived.WRITER_KEY_HALVES.items()}
    assert unseal(kubeseal, key_pair, READER, ciphertexts) == opened_as
    with pytest.raises(Unopened):
        _ = unseal(kubeseal, key_pair, READER, ciphertexts, name=conventions.sealed.ETCD_WRITER_KEY.name)
    assert stacks.runner(PHYSICAL).plain == {}


def test_the_reader_seal_writes_the_readers_paths_and_no_writer_keys(backed: Stacks) -> None:
    # `physical` exports every key at once; the writer keys are the other
    # command's, so a seal that walked the whole export would write them too.
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    sealed = derived.b2_reader_seal(sealer=sealer)

    assert sealed == [value.name for value in conventions.sealed.READER_KEYS_BY_SCOPE.values()]
    written_paths = {stack: set(backed.runner(stack).plain) for stack in DECLARING}
    expected = {
        stack: {
            value.path(field)
            for value in conventions.sealed.READER_KEYS_BY_SCOPE.values()
            if value.stack == stack
            for field in value.keys
        }
        for stack in DECLARING
    }
    assert written_paths == expected


def test_an_only_that_names_a_writer_key_refuses_the_reader_seal_before_physical_is_read(backed: Stacks) -> None:
    # The uploader's key is sealed by the writer command, and only there.
    name = conventions.sealed.ETCD_WRITER_KEY.name
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_reader_seal(sealer=sealer, only=name)

    assert not [args for args in backed.runner(PHYSICAL).invocations if args[:2] == ['stack', 'output']]
    assert nothing_written(backed)


def test_a_reader_physical_does_not_export_refuses_its_seal_before_anything_is_written(backed: Stacks) -> None:
    # The state before the `physical` apply that declares the reader: the
    # writer keys are there, and the reader is not.
    backed.runner(PHYSICAL).outputs = {BACKUP_KEYS: EXPORTED}
    sealer = sealing.Sealer(open_stack=backed.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.b2_reader_seal(sealer=sealer)

    assert nothing_written(backed)


@dataclass
class UnderOwnPassphrases:
    """Every stack's recorded `pulumi` behind the one runner a `credentials` command starts.

    A run against a stack is refused with `incorrect passphrase` unless it is
    given that stack's own, as its stack file's salt refuses it. Listing the
    stacks decrypts nothing and is answered under any passphrase.
    """

    runners: dict[str, PathPulumi]
    passphrases: dict[str, str]

    def __call__(
        self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None, timeout: float | None = None
    ) -> str:
        _ = timeout
        if list(args) == ['stack', 'ls', '--json']:
            return json.dumps([{'name': name} for name in self.runners])
        stack = args[list(args).index('--stack') + 1]
        if env.get(pulumi_config.PASSPHRASE_ENV) != self.passphrases[stack]:
            raise pulumi_cli.PulumiRefused(f'`pulumi {" ".join(args)}` failed: error: incorrect passphrase')
        return self.runners[stack](args, cwd=cwd, env=env, stdin=stdin)


@pytest.mark.parametrize(
    ('row', 'value', 'scope'),
    [
        (derived.B2_WRITER_ROW, conventions.sealed.ETCD_WRITER_KEY, conventions.ETCD_SCOPE),
        (derived.B2_READER_ROW, READER, conventions.ETCD_READER_SCOPE),
    ],
    ids=[derived.B2_WRITER_ROW, derived.B2_READER_ROW],
)
def test_a_bucket_key_seal_needs_no_kit_on_a_machine_holding_both_passphrase_slots(
    tmp_path: Path,
    credential_files: Path,
    monkeypatch: pytest.MonkeyPatch,
    row: str,
    value: conventions.sealed.SealedValue,
    scope: str,
) -> None:
    """`credentials derived <row> seal --only <value>`, the command as the operator runs it.

    It reads `physical`'s state under that stack's passphrase and writes into
    the row's stack under the stack passphrase, each from its workstation
    slot. Both commands that seal a bucket key, the etcd snapshots' uploader
    key and their reader, are held to it.
    The kit is a real one, locked, every prompt fails the case, and the
    escrow holds nothing, so a run that reached for either would stop. Only
    `kubeseal` is stood in for.
    """
    credential_files.mkdir(parents=True)
    _ = (credential_files / workstation.PASSPHRASE).write_text('the-stack-passphrase\n')
    _ = (credential_files / workstation.PHYSICAL_PASSPHRASE).write_text('the-physical-passphrase\n')
    kit = kdbx.KdbxStore.create(tmp_path / 'kit.kdbx', 'kit-password')
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    _ = (bundle / 'backend-url').write_text('postgres://operator@192.0.2.10:5432/pulumi_state\n')

    def unasked(prompt: str = '') -> str:
        raise AssertionError(f'the run prompted: {prompt}')

    monkeypatch.setattr('getpass.getpass', unasked)
    physical_state: dict[str, object] = {BACKUP_KEYS: {scope: (EXPORTED | READER_EXPORTED)[scope]}}
    backend = UnderOwnPassphrases(
        runners={PHYSICAL: PathPulumi(outputs=physical_state), value.stack: PathPulumi()},
        passphrases={PHYSICAL: 'the-physical-passphrase', value.stack: 'the-stack-passphrase'},
    )
    monkeypatch.setattr(pulumi_cli, 'run_pulumi', backend)

    monkeypatch.setattr(sealing, 'Sealer', functools.partial(sealing.Sealer, run=sealed_as_marked))

    status = cli.main(
        [
            '--kdbx',
            str(kit.path),
            '--escrow',
            str(tmp_path / 'escrow'),
            'derived',
            row,
            'seal',
            '--only',
            value.name,
            '--bundle-dir',
            str(bundle),
        ]
    )

    assert status == 0
    assert backend.runners[value.stack].plain == {
        value.path('AWS_ACCESS_KEY_ID'): f'AgB-sealed-{scope}-id',
        value.path('AWS_SECRET_ACCESS_KEY'): f'AgB-sealed-{scope}-secret',
    }


def test_the_session_passwords_record_writes_both_ends_of_the_session(
    tmp_path: Path, credential_files: Path, locked_kit: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`credentials derived bgp record`, the command as the operator runs it.

    It writes into `physical` under that stack's passphrase and into
    `k8s-base` under the stack passphrase, each from its workstation slot.
    Only `kubeseal` is stood in for.
    """
    credential_files.mkdir(parents=True)
    _ = (credential_files / workstation.PASSPHRASE).write_text('the-stack-passphrase\n')
    _ = (credential_files / workstation.PHYSICAL_PASSPHRASE).write_text('the-physical-passphrase\n')
    bundle_dir = tmp_path / 'bundle'
    bundle_dir.mkdir()
    _ = (bundle_dir / 'backend-url').write_text('postgres://operator@192.0.2.10:5432/pulumi_state\n')
    password = tmp_path / 'password'
    _ = password.write_text('a-drawn-password\n')
    backend = UnderOwnPassphrases(
        runners={PHYSICAL: PathPulumi(), K8S_BASE: PathPulumi()},
        passphrases={PHYSICAL: 'the-physical-passphrase', K8S_BASE: 'the-stack-passphrase'},
    )
    monkeypatch.setattr(pulumi_cli, 'run_pulumi', backend)
    monkeypatch.setattr(sealing, 'Sealer', functools.partial(sealing.Sealer, run=sealed_as_marked))

    status = cli.main(
        [
            '--kdbx',
            str(locked_kit),
            '--escrow',
            str(tmp_path / 'escrow'),
            'derived',
            devices.BGP,
            'record',
            '--password-file',
            str(password),
            '--bundle-dir',
            str(bundle_dir),
        ]
    )

    assert status == 0
    assert backend.runners[PHYSICAL].config == {physical.GATEWAY_BGP_PASSWORD: 'a-drawn-password'}
    value = conventions.sealed.BGP_PASSWORD
    assert backend.runners[K8S_BASE].plain == {value.path('password'): 'AgB-sealed-a-drawn-password'}


# -- the etcd restore-verify's age identity ---------------------------------------

ETCD_DRILL = conventions.sealed.ETCD_DRILL_IDENTITY


@pytest.fixture
def pinned_age() -> None:
    """The pinned `age-keygen`, which draws the identity, and `age`, which opens what is encrypted to it.

    Refused when either is missing rather than skipped.
    """
    pinned_tools.require(*pinned_tools.AGE)


def recipients_on_file(path: Path) -> list[str]:
    """The recipient lines of a recipient file, its `#` comments aside."""
    return [line for line in path.read_text().splitlines() if line.strip() and not line.startswith('#')]


@pytest.mark.usefixtures('pinned_age')
def test_what_is_encrypted_to_the_recipient_on_file_opens_with_the_sealed_identity_as_a_file(
    stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair, tmp_path: Path
) -> None:
    """The sealed value, opened as the controller opens the row's SealedSecret, is the recipient file's identity.

    Written out as a pod mounts the Secret, one file per data key, it is an
    identity file `age -i` reads, and it opens a file encrypted to the one
    recipient the run committed -- which is the whole of what the two halves
    owe each other.
    """
    recipient_file = tmp_path / 'etcd-drill-recipient.txt'

    returned = derived.etcd_drill_age_identity(sealer=sealer, recipient_file=recipient_file)

    k8s_base = stacks.runner(K8S_BASE)
    assert set(k8s_base.plain) == {ETCD_DRILL.path(key) for key in ETCD_DRILL.keys}
    assert not k8s_base.config
    assert recipients_on_file(recipient_file) == [returned]
    mounted = tmp_path / 'mounted'
    mounted.mkdir()
    for key, value in unseal(kubeseal, key_pair, ETCD_DRILL, written(stacks, ETCD_DRILL)).items():
        _ = (mounted / key).write_text(value)
    (identity_file,) = mounted.iterdir()
    snapshot = tmp_path / 'snapshot.age'
    _ = snapshot.write_text(age.encrypt('an etcd snapshot', [returned]))
    opened = process_sessions.run(
        [age.BINARY, '--decrypt', '--identity', str(identity_file), str(snapshot)],
        text=True,
        check=True,
        timeout=TIMEOUT,
    )
    assert opened.stdout == 'an etcd snapshot'


@pytest.mark.usefixtures('pinned_age')
def test_running_the_etcd_drill_generator_again_replaces_both_halves(stacks: Stacks, tmp_path: Path) -> None:
    """A second run draws a new identity: one recipient on file, the new one, and the sealed value is its identity."""
    sealer = sealing.Sealer(open_stack=stacks.open, run=sealed_as_marked)
    recipient_file = tmp_path / 'etcd-drill-recipient.txt'
    first = derived.etcd_drill_age_identity(sealer=sealer, recipient_file=recipient_file)

    second = derived.etcd_drill_age_identity(sealer=sealer, recipient_file=recipient_file)

    assert second != first
    assert recipients_on_file(recipient_file) == [second]
    (sealed,) = written(stacks, ETCD_DRILL).values()
    assert age.recipient(sealed.removeprefix('AgB-sealed-').strip()) == second


def test_the_etcd_drill_generator_into_a_k8s_base_that_does_not_exist_draws_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing declaring stack refuses before an identity is drawn, and no recipient lands on file."""
    absent = Stacks()

    def undrawn() -> age.Identity:
        raise AssertionError('an identity was drawn before the seal found its stack')

    monkeypatch.setattr(derived.age, 'generate', undrawn)
    sealer = sealing.Sealer(open_stack=absent.open, run=sealed_as_marked)
    recipient_file = tmp_path / 'etcd-drill-recipient.txt'

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.etcd_drill_age_identity(sealer=sealer, recipient_file=recipient_file)
    assert not recipient_file.exists()
    assert absent.runner(K8S_BASE).plain == {}


@pytest.mark.usefixtures('pinned_age')
def test_a_seal_that_fails_leaves_the_recipient_on_file_as_it_was(stacks: Stacks, tmp_path: Path) -> None:
    """The file is written only after the ciphertext: a refused seal leaves the recipient in service untouched."""

    def prints_nothing(args: Sequence[str], *, stdin: str | None) -> str:
        del args, stdin
        return ''

    sealer = sealing.Sealer(open_stack=stacks.open, run=prints_nothing)
    recipient_file = tmp_path / 'etcd-drill-recipient.txt'
    _ = recipient_file.write_text('# the key in service\nage1inservice\n')

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.etcd_drill_age_identity(sealer=sealer, recipient_file=recipient_file)
    assert recipients_on_file(recipient_file) == ['age1inservice']
    assert stacks.runner(K8S_BASE).plain == {}


@pytest.mark.usefixtures('pinned_age')
def test_the_etcd_drill_generator_needs_no_kit_on_a_machine_holding_its_stacks_passphrase_slot(
    tmp_path: Path, credential_files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`credentials derived etcd-drill-age-identity generate`, the command as the operator runs it.

    It writes into `k8s-base` under the stack passphrase, from its
    workstation slot, and opens no other stack: the backend holds none. The
    kit is a real one, locked, every prompt fails the case, and the escrow
    holds nothing, so a run that reached for either would stop. Only
    `kubeseal` is stood in for, and the recipient file is the case's own.
    """
    credential_files.mkdir(parents=True)
    _ = (credential_files / workstation.PASSPHRASE).write_text('the-stack-passphrase\n')
    kit = kdbx.KdbxStore.create(tmp_path / 'kit.kdbx', 'kit-password')
    bundle_dir = tmp_path / 'bundle'
    bundle_dir.mkdir()
    _ = (bundle_dir / 'backend-url').write_text('postgres://operator@192.0.2.10:5432/pulumi_state\n')

    def unasked(prompt: str = '') -> str:
        raise AssertionError(f'the run prompted: {prompt}')

    monkeypatch.setattr('getpass.getpass', unasked)
    backend = UnderOwnPassphrases(runners={K8S_BASE: PathPulumi()}, passphrases={K8S_BASE: 'the-stack-passphrase'})
    monkeypatch.setattr(pulumi_cli, 'run_pulumi', backend)

    monkeypatch.setattr(sealing, 'Sealer', functools.partial(sealing.Sealer, run=sealed_as_marked))
    recipient_file = tmp_path / 'etcd-drill-recipient.txt'

    def in_the_case(path: Path) -> Path:
        assert path == derived.ETCD_DRILL_RECIPIENT_FILE
        return recipient_file

    monkeypatch.setattr(derived, 'committed_target', in_the_case)

    status = cli.main(
        [
            '--kdbx',
            str(kit.path),
            '--escrow',
            str(tmp_path / 'escrow'),
            'derived',
            derived.ETCD_DRILL_AGE_IDENTITY_ROW,
            'generate',
            '--bundle-dir',
            str(bundle_dir),
        ]
    )

    assert status == 0
    (on_file,) = recipients_on_file(recipient_file)
    assert set(backend.runners[K8S_BASE].plain) == {ETCD_DRILL.path(key) for key in ETCD_DRILL.keys}
    (sealed,) = backend.runners[K8S_BASE].plain.values()
    assert age.recipient(sealed.removeprefix('AgB-sealed-').strip()) == on_file


# -- what the stack files hold ------------------------------------------------


def committed_sealed(files: StackFiles) -> dict[str, dict[str, dict[str, str]]]:
    """What every committed `Pulumi.<stack>.yaml` holds under the sealed key, by stack."""
    key = f'{files.project}:{conventions.sealed.CONFIG_KEY}'
    found: dict[str, dict[str, dict[str, str]]] = {}
    for stack in files.stacks():
        held = files.config(stack).get(key)
        if held is not None:
            found[stack] = cast('dict[str, dict[str, str]]', held)
    return found


def is_sealed(ciphertext: object) -> bool:
    """Whether `ciphertext` has the shape of `kubeseal`'s hybrid encryption.

    Base64 of a two-byte length, an RSA-encrypted session key of that length
    -- a whole RSA modulus, 256 bytes or more -- and the sealed data after it.
    A value in the clear, a password or a token, does not decode to that.
    """
    if not isinstance(ciphertext, str):
        return False
    try:
        raw = base64.b64decode(ciphertext, validate=True)
    except ValueError:
        return False
    length = int.from_bytes(raw[:2], 'big')
    return length >= 256 and length % 256 == 0 and len(raw) > 2 + length


def test_the_ciphertext_check_takes_what_kubeseal_seals_and_refuses_a_value_in_the_clear(
    sealer: sealing.Sealer,
) -> None:
    (ciphertext,) = sealer.seal(conventions.sealed.DNS01_TOKEN, {'api-token': 'a-token'}).values()

    assert is_sealed(ciphertext)
    assert not is_sealed('a-token')
    assert not is_sealed(base64.b64encode(b'a password in the clear').decode())


def test_every_value_a_stack_file_holds_sealed_is_ciphertext(committed_stack_files: StackFiles) -> None:
    """Nothing under the sealed key is a secret in the clear, ported or sealed here.

    The ciphertexts ported from the legacy cluster are copied in by hand
    (declarative/workloads.md §5), and a hand can paste the wrong half of a
    manifest. `apps` holds them, so it has something under the key.
    """
    held = committed_sealed(committed_stack_files)

    assert held.get(APPS)
    for stack, values in held.items():
        for name, data in values.items():
            assert data, f'{stack}: {name} holds no data key'
            unsealed = sorted(key for key, ciphertext in data.items() if not is_sealed(ciphertext))
            assert not unsealed, f'{stack}: {name} holds {unsealed} as something other than kubeseal ciphertext'


def test_a_value_a_stack_file_holds_under_a_census_rows_name_carries_that_rows_keys(
    committed_stack_files: StackFiles,
) -> None:
    """A value under the name of a census row is that row's, so no ported value is named like one.

    Both live under the one sealed key of the declaring stack, keyed by name:
    a writer key named like an application's own ported Secret would land
    beside that Secret's data keys, and the program would read the two as one.
    """
    for stack, values in committed_sealed(committed_stack_files).items():
        for name, data in values.items():
            row = conventions.sealed.VALUES.get(name)
            if row is not None and row.stack == stack:
                assert sorted(data) == sorted(row.keys), f'{stack}: {name}'


# -- the state table's upkeep bundle --------------------------------------------

UPKEEP_BUNDLE = conventions.sealed.STATE_UPKEEP_BUNDLE


def _public(key: object) -> bytes:
    """A public key as DER SubjectPublicKeyInfo, which two keys compare by."""
    assert isinstance(key, ec.EllipticCurvePublicKey), type(key)
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def test_the_upkeep_seal_writes_a_bundle_of_upkeep_at_the_rows_paths(
    stacks: Stacks, sealer: sealing.Sealer, kubeseal: str, key_pair: KeyPair, vault: escrow.Vault, tmp_path: Path
) -> None:
    """Every part lands at the row's path in `k8s-base`, and the parts open as a client bundle for `upkeep`.

    Opened as the controller opens the row's SealedSecret and written under
    each data key into a directory, which is how the pod mounts it: the
    directory reads as a bundle naming `upkeep` at the box's address, its
    certificate names `upkeep` and is the escrowed CA's, and its key is the
    certificate's. That such a bundle logs in as `upkeep` on a box is
    `tests/test_state_roles.py`'s.
    """
    _ = escrow.generate(vault, escrow.CA)
    authority = pki.Authority.from_pem(vault.recover(escrow.CA))

    expires = derived.state_backend_upkeep(lambda: vault, sealer=sealer)

    k8s_base = stacks.runner(K8S_BASE)
    assert set(k8s_base.plain) == {UPKEEP_BUNDLE.path(key) for key in UPKEEP_BUNDLE.keys}
    assert not k8s_base.config
    directory = tmp_path / 'upkeep'
    directory.mkdir()
    for name, part in unseal(kubeseal, key_pair, UPKEEP_BUNDLE, written(stacks, UPKEEP_BUNDLE)).items():
        _ = (directory / name).write_text(part)
    assert bundle.read(directory, bundle.Purpose.QUERY) == (
        f'postgres://{settings.UPKEEP_ROLE}@{settings.ADDRESS}:{settings.PORT}/{settings.DATABASE}?sslmode=verify-full'
    )
    certificate = x509.load_pem_x509_certificate(Path(bundle.ssl_env(directory)[bundle.CERT_ENV]).read_bytes())
    ca = x509.load_pem_x509_certificate(Path(bundle.ssl_env(directory)[bundle.CA_ENV]).read_bytes())
    key = serialization.load_pem_private_key(Path(bundle.ssl_env(directory)[bundle.KEY_ENV]).read_bytes(), None)
    assert [name.value for name in certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)] == [
        settings.UPKEEP_ROLE
    ]
    certificate.verify_directly_issued_by(ca)
    assert _public(ca.public_key()) == _public(
        x509.load_pem_x509_certificate(authority.certificate().cert_pem).public_key()
    )
    assert _public(key.public_key()) == _public(certificate.public_key())
    assert expires == certificate.not_valid_after_utc


def test_the_upkeep_seal_into_a_k8s_base_that_does_not_exist_opens_no_escrow() -> None:
    """A missing declaring stack refuses before the escrow is opened, which is the kit's prompt."""
    absent = Stacks()

    def unopened() -> escrow.Vault:
        raise AssertionError('the escrow was opened before the seal found its stack')

    sealer = sealing.Sealer(open_stack=absent.open, run=sealed_as_marked)

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.state_backend_upkeep(unopened, sealer=sealer)
    assert absent.runner(K8S_BASE).plain == {}


# -- the sealing key -------------------------------------------------------------

SEALING_LABEL = escrow.SEALING_KEY

#: When generation 1 of the cases below starts. The cases are about the order
#: of the keys' starts, so every other key is placed against this one.
START = dt.datetime(2026, 11, 19, 9, 42, 54, tzinfo=dt.UTC)


def _certificate(start: dt.datetime) -> str:
    """A self-signed certificate that starts at `start`, over a key of its own: all a restore reads of a key."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'sealed-secret')])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + sealing.KEY_VALIDITY)
        .sign(key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM).decode()


def _sealing_value(start: dt.datetime) -> str:
    """A sealing key as a controller's Secret holds it, its certificate starting at `start`: the certificate, then the key."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'sealed-secret')])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + sealing.KEY_VALIDITY)
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )
    return f'{certificate.public_bytes(serialization.Encoding.PEM).decode()}{pem.decode()}'


def _certificate_of(value: str) -> str:
    return sealing.SealingKey.parse(value).certificate


def test_restore_writes_a_missing_generation_retires_a_later_stray_and_leaves_an_earlier_legacy_key() -> None:
    """The cluster after a controller started without the escrow's newest generation.

    Generation 2 is missing, so it is written. The controller drew a key of
    its own when it started, later than generation 2, which would take its
    place as the key sealed to, so it is retired. A legacy key starts before
    every generation and is left for the decommission. So is the
    controller's own Secret of generation 1, the key imported as it, which
    starts no later than generation 2.
    """
    first, second = _certificate(START), _certificate(START + dt.timedelta(days=21))
    cluster = [
        sealing.ClusterKey(sealing.key_secret_name(1), sealing.ACTIVE, first),
        sealing.ClusterKey('sealed-secrets-keygn5br', sealing.ACTIVE, first),
        sealing.ClusterKey(
            'sealed-secrets-keylegcy', sealing.ACTIVE, _certificate(dt.datetime(2021, 6, 17, tzinfo=dt.UTC))
        ),
        sealing.ClusterKey('sealed-secrets-keystray', sealing.ACTIVE, _certificate(START + dt.timedelta(days=30))),
    ]

    plan = sealing.restore_plan({1: first, 2: second}, cluster)

    assert plan == sealing.Restore(write=(2,), retire=('sealed-secrets-keystray',))


def test_a_cluster_holding_every_generation_and_nothing_later_is_left_as_it_is() -> None:
    """A second run changes nothing, and a generation someone retired stays retired.

    A Secret named for a generation that holds another certificate is
    written again: the name is the generation's, and what it holds has to be.
    """
    first, second, third = (_certificate(START + dt.timedelta(days=days)) for days in (0, 21, 42))
    held = [
        sealing.ClusterKey(sealing.key_secret_name(1), sealing.RETIRED, first),
        sealing.ClusterKey(sealing.key_secret_name(2), sealing.ACTIVE, second),
        sealing.ClusterKey(sealing.key_secret_name(3), sealing.ACTIVE, third),
        sealing.ClusterKey(
            'sealed-secrets-keylegcy', sealing.ACTIVE, _certificate(dt.datetime(2021, 6, 17, tzinfo=dt.UTC))
        ),
        sealing.ClusterKey('sealed-secrets-keyold', sealing.RETIRED, _certificate(START + dt.timedelta(days=60))),
    ]

    assert not sealing.restore_plan({1: first, 2: second, 3: third}, held).changes

    replaced = [*held[:2], sealing.ClusterKey(sealing.key_secret_name(3), sealing.ACTIVE, _certificate(START))]
    assert sealing.restore_plan({1: first, 2: second, 3: third}, replaced).write == (3,)


def test_a_generation_the_escrow_here_lacks_refuses_the_restore_rather_than_being_retired() -> None:
    """A checkout behind the escrow the cluster was restored from would otherwise retire the newest generation."""
    first, second, third = (_certificate(START + dt.timedelta(days=days)) for days in (0, 21, 42))
    cluster = [
        sealing.ClusterKey(sealing.key_secret_name(number), sealing.ACTIVE, certificate)
        for number, certificate in ((1, first), (2, second), (3, third))
    ]

    with pytest.raises(pulumi_config.SlotRefused):
        _ = sealing.restore_plan({1: first, 2: second}, cluster)


@dataclass
class Controller:
    """The controller's namespace behind a stand-in `kubectl` and `kubeseal --fetch-cert`, holding state across calls.

    Secrets are kept by name, each with its label's value and its
    certificate. A rollout restart makes the served certificate the
    latest-starting active key's, as the controller's start does; it can be
    told to fail, or to take no effect. What a case reads afterwards is what
    the cluster holds: the labels, the served certificate, and how many
    restarts the API server accepted.
    """

    secrets: dict[str, tuple[str, str]] = field(default_factory=dict[str, tuple[str, str]])
    served: str | None = None
    installed: bool = True
    fail_restart: int = 0
    ignore_restart: bool = False
    restarts: int = 0

    def labels(self) -> dict[str, str]:
        return {name: state for name, (state, _) in self.secrets.items()}

    def kubectl(self, args: Sequence[str], *, stdin: str | None, timeout: float) -> str:
        del timeout
        argv = list(args)
        assert argv[:4] == ['--kubeconfig', argv[1], '--namespace', conventions.SEALING_NAMESPACE], argv
        match argv[4:]:
            case ['get', 'secrets', '--selector', sealing.KEY_LABEL, '--output', _]:
                return ''.join(
                    f'{name} {state} {base64.b64encode(certificate.encode()).decode()}\n'
                    for name, (state, certificate) in self.secrets.items()
                )
            case ['apply', '--server-side', '--field-manager', _, '--filename', '-']:
                assert stdin is not None
                manifest = cast('dict[str, dict[str, str]]', json.loads(stdin))
                certificate = base64.b64decode(manifest['data']['tls.crt']).decode()
                self.secrets[manifest['metadata']['name']] = (sealing.ACTIVE, certificate)
                return ''
            case ['label', 'secret', name, label, '--overwrite']:
                assert label == f'{sealing.KEY_LABEL}={sealing.RETIRED}'
                self.secrets[name] = (sealing.RETIRED, self.secrets[name][1])
                return ''
            case ['get', 'deployment', conventions.SEALING_CONTROLLER, '--ignore-not-found', '--output', 'name']:
                return f'deployment.apps/{conventions.SEALING_CONTROLLER}\n' if self.installed else ''
            case ['rollout', 'restart', _]:
                if self.fail_restart:
                    self.fail_restart -= 1
                    raise sealing.ToolRefused('kubectl refused: the connection to the server was lost')
                self.restarts += 1
                if not self.ignore_restart:
                    active = [certificate for state, certificate in self.secrets.values() if state == sealing.ACTIVE]
                    self.served = max(active, key=sealing.not_before)
                return ''
            case ['rollout', 'status', *_]:
                return ''
            case _:
                raise AssertionError(f'kubectl asked something the controller does not answer: {argv}')

    def kubeseal(self, args: Sequence[str], *, stdin: str | None) -> str:
        del stdin
        assert '--fetch-cert' in args
        if self.served is None:
            raise sealing.ToolRefused('kubeseal refused: no endpoints available for service')
        return self.served


@pytest.fixture
def escrowed_key(vault: escrow.Vault, stacks: Stacks, tmp_path: Path) -> tuple[str, Path]:
    """Generation 1 escrowed and its certificate committed, and `physical` exporting a kubeconfig."""
    stacks.runner(PHYSICAL).outputs[conventions.PHYSICAL_OUTPUTS.kubeconfig] = KUBECONFIG
    committed = tmp_path / 'sealing-certificate.pem'
    value = _sealing_value(START)
    _ = derived.sealing_key_import(lambda: vault, value, certificate_file=committed)
    return _certificate_of(value), committed


def _restore(vault: escrow.Vault, stacks: Stacks, committed: Path, controller: Controller) -> sealing.Restore:
    return derived.sealing_key_restore(
        lambda: vault,
        registry=vault.registry,
        physical=stacks.open(PHYSICAL),
        certificate_file=committed,
        kubectl=controller.kubectl,
        kubeseal=controller.kubeseal,
    )


def test_a_late_restore_writes_retires_restarts_and_confirms_and_one_cut_short_is_finished_by_the_next(
    vault: escrow.Vault, stacks: Stacks, escrowed_key: tuple[str, Path]
) -> None:
    """The controller started first and drew a key of its own; the restore that follows is still right.

    The first run's restart is lost, so the controller still serves its own
    key. The second run has nothing left to write or retire, and restarts
    because of what is served. A third run on the repaired cluster restarts
    nothing.
    """
    first, committed = escrowed_key
    stray = _certificate(START + dt.timedelta(days=21))
    controller = Controller(
        secrets={
            'sealed-secrets-keylegcy': (sealing.ACTIVE, _certificate(dt.datetime(2021, 6, 17, tzinfo=dt.UTC))),
            'sealed-secrets-keystray': (sealing.ACTIVE, stray),
        },
        served=stray,
        fail_restart=1,
    )

    held = {
        sealing.key_secret_name(1): sealing.ACTIVE,
        'sealed-secrets-keylegcy': sealing.ACTIVE,
        'sealed-secrets-keystray': sealing.RETIRED,
    }

    with pytest.raises(sealing.ToolRefused):
        _ = _restore(vault, stacks, committed, controller)
    assert controller.labels() == held
    assert (controller.restarts, controller.served) == (0, stray)

    assert not _restore(vault, stacks, committed, controller).changes
    assert controller.labels() == held
    assert controller.restarts == 1
    assert controller.served is not None and sealing.same_certificate(controller.served, first)

    _ = _restore(vault, stacks, committed, controller)
    assert controller.labels() == held
    assert controller.restarts == 1
    assert controller.served is not None and sealing.same_certificate(controller.served, first)


def test_a_restart_the_controller_does_not_take_refuses_the_restore(
    vault: escrow.Vault, stacks: Stacks, escrowed_key: tuple[str, Path]
) -> None:
    _, committed = escrowed_key
    stray = _certificate(START + dt.timedelta(days=21))
    controller = Controller(
        secrets={'sealed-secrets-keystray': (sealing.ACTIVE, stray)}, served=stray, ignore_restart=True
    )

    with pytest.raises(pulumi_config.SlotRefused):
        _ = _restore(vault, stacks, committed, controller)
    assert controller.labels() == {
        sealing.key_secret_name(1): sealing.ACTIVE,
        'sealed-secrets-keystray': sealing.RETIRED,
    }
    assert (controller.restarts, controller.served) == (1, stray)


def test_a_restore_before_the_controller_is_installed_writes_the_keys_and_restarts_nothing(
    vault: escrow.Vault, stacks: Stacks, escrowed_key: tuple[str, Path]
) -> None:
    """A first install: the controller's first start reads what was written."""
    first, committed = escrowed_key
    controller = Controller(installed=False)

    assert _restore(vault, stacks, committed, controller) == sealing.Restore(write=(1,), retire=())
    assert controller.labels() == {sealing.key_secret_name(1): sealing.ACTIVE}
    assert (controller.restarts, controller.served) == (0, None)
    assert sealing.same_certificate(controller.secrets[sealing.key_secret_name(1)][1], first)


def test_a_failed_write_of_a_sealing_key_quotes_none_of_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kubectl = tmp_path / sealing.KUBECTL
    _ = kubectl.write_text('#!/bin/sh\ntee /dev/stderr\nexit 7\n')
    kubectl.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path), prepend=os.pathsep)
    key = sealing.SealingKey.parse(_sealing_value(START))

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        sealing.Cluster(tmp_path / 'kubeconfig').write(sealing.key_secret_name(1), key)

    # The whole traceback, the exceptions the refusal was raised from included.
    printed = ''.join(traceback.format_exception(refused.value))
    assert base64.b64encode(key.key.encode()).decode() not in printed
    assert 'exit 7' in printed


@contextlib.contextmanager
def _serving(directory: Path, secrets: Sequence[Mapping[str, object]]) -> Generator[Path]:
    """The kubeconfig of an API server on loopback that lists `secrets` in the controller's namespace."""
    resource = {'name': 'secrets', 'singularName': 'secret', 'namespaced': True, 'kind': 'Secret', 'verbs': ['list']}
    answers: dict[str, dict[str, object]] = {
        '/api': {'kind': 'APIVersions', 'versions': ['v1']},
        '/apis': {'kind': 'APIGroupList', 'apiVersion': 'v1', 'groups': []},
        '/api/v1': {'kind': 'APIResourceList', 'groupVersion': 'v1', 'resources': [resource]},
        f'/api/v1/namespaces/{conventions.SEALING_NAMESPACE}/secrets': {
            'kind': 'SecretList',
            'apiVersion': 'v1',
            'metadata': {},
            'items': [{'kind': 'Secret', 'apiVersion': 'v1', **secret} for secret in secrets],
        },
    }

    class Api(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            answer = answers.get(self.path.partition('?')[0])
            body = json.dumps(answer or {}).encode()
            self.send_response(404 if answer is None else 200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            _ = self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's own name
            pass

    with local_server.serving(http.server.ThreadingHTTPServer(('127.0.0.1', 0), Api)) as url:
        kubeconfig = directory / 'kubeconfig'
        cluster = {'name': 'it', 'cluster': {'server': url}}
        context = {'name': 'it', 'context': {'cluster': 'it', 'user': ''}}
        _ = kubeconfig.write_text(
            json.dumps(
                {
                    'apiVersion': 'v1',
                    'kind': 'Config',
                    'clusters': [cluster],
                    'contexts': [context],
                    'current-context': 'it',
                }
            )
        )
        yield kubeconfig


def test_a_listing_with_a_secret_that_holds_no_data_prints_no_other_secrets_private_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kubectl = pinned_tools.located(sealing.KUBECTL)
    monkeypatch.setenv('KUBECACHEDIR', str(tmp_path / 'cache'))
    key = sealing.SealingKey.parse(_sealing_value(START))
    data = {
        name: base64.b64encode(text.encode()).decode()
        for name, text in (('tls.crt', key.certificate), ('tls.key', key.key))
    }
    labels = {sealing.KEY_LABEL: sealing.ACTIVE}
    printed: list[str] = []

    def run(args: Sequence[str], *, stdin: str | None, timeout: float) -> str:
        ran = process_sessions.run([kubectl, *args], input=stdin, text=True, timeout=timeout)
        printed.extend((ran.stdout, ran.stderr))
        return ran.stdout

    secrets = [
        {'metadata': {'name': 'whole', 'labels': labels}, 'data': data},
        {'metadata': {'name': 'bare', 'labels': labels}},
    ]
    with _serving(tmp_path, secrets) as kubeconfig, pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = sealing.Cluster(kubeconfig, run=run).keys()

    assert 'bare' in str(refused.value), 'the refusal does not name the Secret'
    everything = ''.join(printed)
    assert data['tls.crt'] in everything, 'the listing never reached the whole Secret'
    assert data['tls.key'] not in everything


def _stack_files(directory: Path, files: Mapping[str, Mapping[str, Mapping[str, str]]]) -> None:
    """A checkout's project file and stack files, each stack's sealed values as `files` gives them."""
    _ = (directory / 'Pulumi.yaml').write_text(json.dumps({'name': 'a-project'}))
    for stack, held in files.items():
        config = {f'a-project:{conventions.sealed.CONFIG_KEY}': held}
        _ = (directory / f'Pulumi.{stack}.yaml').write_text(json.dumps({'config': config}))


def test_a_ciphertext_is_ported_unless_a_census_row_places_it_in_the_stack_that_holds_it() -> None:
    row = conventions.sealed.DKIM_EXIM
    placed, no_row, elsewhere = (
        sealing.Ciphertext(stack=stack, name=name, key='key', value='AgCiphertext')
        for stack, name in ((row.stack, row.name), (row.stack, 'a-name-no-row-has'), ('a-stack-of-no-row', row.name))
    )

    assert sealing.ported([placed, no_row, elsewhere]) == [no_row, elsewhere]


def test_check_says_which_generations_open_each_ciphertext_and_lists_a_ported_one_apart(
    vault: escrow.Vault, tmp_path: Path
) -> None:
    """Each ciphertext a census row places is opened as that row's Secret under each generation, offline.

    One opens under generation 1 alone and one, namespace-wide, under
    generation 2 alone; one sealed to a key the escrow does not hold opens
    under none. A value no row names is a ported one, listed apart rather
    than opened.
    """
    first, second = _sealing_value(START), _sealing_value(START + dt.timedelta(days=21))
    for value in (first, second):
        _ = escrow.adopt(vault, SEALING_LABEL, value)
    stranger = _certificate_of(_sealing_value(START))
    dns01, bgp = conventions.sealed.DNS01_TOKEN, conventions.sealed.BGP_PASSWORD
    writer = next(value for value in conventions.sealed.NAMESPACE_WRITER_KEYS if value.stack == dns01.stack)
    _stack_files(
        tmp_path,
        {
            dns01.stack: {
                dns01.name: dict.fromkeys(dns01.keys, sealed_to(_certificate_of(first), dns01)),
                bgp.name: dict.fromkeys(bgp.keys, sealed_to(stranger, bgp)),
                writer.name: dict.fromkeys(writer.keys, sealed_to(_certificate_of(second), writer)),
            },
            conventions.STACK_NAMES.apps: {'immich': {'redis_pass': 'AgB-sealed-under-a-legacy-key'}},
        },
    )

    found = derived.sealing_key_check(lambda: vault, registry=vault.registry, directory=tmp_path, run=recovery_unseal)

    assert {(ciphertext.name, ciphertext.key): opened for ciphertext, opened in found.opened.items()} == {
        **{(dns01.name, key): (1,) for key in dns01.keys},
        **{(bgp.name, key): () for key in bgp.keys},
        **{(writer.name, key): (2,) for key in writer.keys},
    }
    assert [(ciphertext.stack, ciphertext.name) for ciphertext in found.ported] == [
        (conventions.STACK_NAMES.apps, 'immich')
    ]
    assert {ciphertext.name for ciphertext in found.unopened} == {bgp.name}
    assert set(found.refused) == set(found.unopened)


def test_a_ciphertext_opens_as_its_rows_secret_under_the_key_it_was_sealed_to_and_under_no_other(
    sealer: sealing.Sealer, key_pair: KeyPair, tmp_path: Path
) -> None:
    """What `check` asks of the real tool: the SealedSecret it builds for a row is the one the ciphertext opens as.

    A strict row and a namespace-wide one, since the scope's annotation is
    part of what the ciphertext is bound to; under another key, the tool's
    refusal is the answer no.
    """
    other = tmp_path / 'other.key'
    _ = other.write_text(sealing.SealingKey.parse(_sealing_value(START)).key)
    for value in (conventions.sealed.DNS01_TOKEN, conventions.sealed.NAMESPACE_WRITER_KEYS[0]):
        for key, ciphertext in sealer.seal(value, dict.fromkeys(value.keys, 'a-value')).items():
            held = sealing.Ciphertext(stack=value.stack, name=value.name, key=key, value=ciphertext)

            assert sealing.refusal(held, value, key_pair.private_key) is None
            assert sealing.refusal(held, value, other) is not None


def test_a_value_sealed_with_no_cluster_opens_under_the_generation_whose_certificate_is_committed(
    vault: escrow.Vault, kubeseal: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real tool on both sides, and nothing to reach: no `physical` in the backend, and no kubeconfig on the machine.

    Each value is sealed while a generation is the newest and opened by
    `check` as the controller would, so what a seal encrypts to and what the
    escrow opens are one key, and a value sealed after the next generation is
    drawn opens under that one.
    """
    _ = kubeseal
    monkeypatch.setenv('KUBECONFIG', str(tmp_path / 'no-cluster'))
    committed = tmp_path / 'sealing-certificate.pem'
    found = Stacks()
    found.runner(K8S_BASE).stacks.append(K8S_BASE)
    sealed: dict[str, dict[str, str]] = {}
    values = (conventions.sealed.DNS01_TOKEN, conventions.sealed.BGP_PASSWORD)
    now = dt.datetime.now(dt.UTC)  # noqa: TID251 -- the date: `kubeseal` holds the certificate to the real one

    for start, value in zip((now - dt.timedelta(days=21), now - dt.timedelta(days=1)), values, strict=True):
        _ = derived.sealing_key_import(lambda: vault, _sealing_value(start), certificate_file=committed)
        sealer = sealing.Sealer(open_stack=found.open, certificate=committed)
        sealer.deliver(value, dict.fromkeys(value.keys, 'a-value'))
        sealed[value.name] = written(found, value)

    files = tmp_path / 'checkout'
    files.mkdir()
    _stack_files(files, {K8S_BASE: sealed})
    opened = derived.sealing_key_check(lambda: vault, registry=vault.registry, directory=files).opened
    assert {ciphertext.name: generations for ciphertext, generations in opened.items()} == {
        values[0].name: (1,),
        values[1].name: (2,),
    }


def test_a_checkout_with_no_certificate_has_nothing_to_seal_with_and_names_the_command_that_writes_one(
    stacks: Stacks, tmp_path: Path
) -> None:
    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = sealing.Sealer(open_stack=stacks.open, certificate=tmp_path / 'absent.pem')

    assert ('derived', derived.SEALING_KEY_ROW, 'generate') in named_leaves(str(refused.value))


@pytest.mark.parametrize(
    'command',
    [
        *dict.fromkeys(value.sealed_by for value in conventions.sealed.VALUES.values()),
        # The rows whose `record` seals the value it takes, beside the `seal`
        # the census names.
        dataclasses.replace(conventions.sealed.BGP_PASSWORD.sealed_by, verb='record'),
        dataclasses.replace(conventions.sealed.GITHUB_ALERTS_KEY.sealed_by, verb='record'),
        dataclasses.replace(conventions.sealed.GITHUB_TRIGGER_KEY.sealed_by, verb='record'),
    ],
    ids=str,
)
def test_a_sealing_command_with_no_certificate_to_seal_to_asks_for_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    locked_kit: Path,
    caplog: pytest.LogCaptureFixture,
    command: conventions.sealed.SealingCommand,
) -> None:
    """The refusal comes ahead of every password and every value the command takes."""
    absent = tmp_path / 'absent.pem'
    monkeypatch.setattr(sealing, 'Sealer', functools.partial(sealing.Sealer, certificate=absent))

    def unasked(prompt: str = '') -> str:
        raise AssertionError(f'the run prompted: {prompt}')

    monkeypatch.setattr('getpass.getpass', unasked)
    monkeypatch.setattr('builtins.input', unasked)

    status = cli.main(
        ['--kdbx', str(locked_kit), '--escrow', str(tmp_path / 'escrow'), 'derived', command.row, command.verb]
    )

    assert status == 1
    assert str(absent) in caplog.text


def test_an_expired_certificate_has_nothing_sealed_to_it_and_the_refusal_names_the_command_that_replaces_it(
    stacks: Stacks, tmp_path: Path
) -> None:
    expired = tmp_path / 'sealing-certificate.pem'
    _ = expired.write_text(_certificate_of(_sealing_value(START - 2 * sealing.KEY_VALIDITY)))

    with pytest.raises(pulumi_config.SlotRefused) as refused:
        _ = sealing.Sealer(open_stack=stacks.open, certificate=expired)

    assert str(expired) in str(refused.value)
    assert ('derived', derived.SEALING_KEY_ROW, 'generate') in named_leaves(str(refused.value))


def test_import_files_a_key_once_and_commits_the_newest_generations_certificate(
    vault: escrow.Vault, tmp_path: Path
) -> None:
    """Generation 1 is the cluster's own key; a re-run files nothing, and a later key is the next generation."""
    committed = tmp_path / 'sealing-certificate.pem'
    first, second = _sealing_value(START), _sealing_value(START + dt.timedelta(days=21))

    assert derived.sealing_key_import(lambda: vault, first, certificate_file=committed) == 1
    assert sealing.same_certificate(committed.read_text(), _certificate_of(first))
    assert derived.sealing_key_import(lambda: vault, first, certificate_file=committed) == 1
    assert vault.registry.generations(SEALING_LABEL) == [1]
    assert derived.sealing_key_import(lambda: vault, second, certificate_file=committed) == 2
    assert sealing.same_certificate(committed.read_text(), _certificate_of(second))
    assert sealing.SealingKey.parse(vault.recover(SEALING_LABEL, 2)) == sealing.SealingKey.parse(second)


def test_import_refuses_a_key_that_starts_no_later_than_the_newest_generation(
    vault: escrow.Vault, tmp_path: Path
) -> None:
    """The controller seals to the key that starts latest, so an earlier one filed after the newest would never be it."""
    committed = tmp_path / 'sealing-certificate.pem'
    newest = _sealing_value(START)
    _ = derived.sealing_key_import(lambda: vault, newest, certificate_file=committed)

    with pytest.raises(escrow.EscrowError):
        _ = derived.sealing_key_import(
            lambda: vault, _sealing_value(START - dt.timedelta(days=30)), certificate_file=committed
        )
    assert vault.registry.generations(SEALING_LABEL) == [1]
    assert sealing.same_certificate(committed.read_text(), _certificate_of(newest))


def test_import_refuses_a_certificate_over_another_key_before_the_kit_is_opened(tmp_path: Path) -> None:
    """A pair that does not belong together escrows nothing and asks for no kit."""
    certificate = _certificate_of(_sealing_value(START))
    key = sealing.SealingKey.parse(_sealing_value(START)).key

    def unopened() -> escrow.Vault:
        raise AssertionError('the kit was opened for a value refused on sight')

    with pytest.raises(pulumi_config.SlotRefused):
        _ = derived.sealing_key_import(
            unopened, f'{certificate}{key}', certificate_file=tmp_path / 'sealing-certificate.pem'
        )


def test_generate_files_a_drawn_key_after_the_newest_and_commits_its_certificate(
    vault: escrow.Vault, tmp_path: Path
) -> None:
    """The drawn key is a pair `import` would take, starting later than the generation before it."""
    committed = tmp_path / 'sealing-certificate.pem'
    _ = derived.sealing_key_import(lambda: vault, _sealing_value(START), certificate_file=committed)

    assert derived.sealing_key_generate(vault, certificate_file=committed) == 2

    drawn = sealing.SealingKey.parse(vault.recover(SEALING_LABEL, 2))
    assert sealing.same_certificate(committed.read_text(), drawn.certificate)
    assert drawn.not_before > START
