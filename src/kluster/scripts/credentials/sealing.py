"""The SealedSecret channel (docs/credentials.md §1 rule 6): a value sealed to the cluster, committed in the clear.

A value the cluster itself consumes reaches it as a SealedSecret, and what
this side writes is the ciphertext alone: `kubeseal` output, which opens with
the cluster's sealing key and nothing else, written as a **plain** value into
the configuration of the stack that declares it, at the path its row in
`conventions.sealed` derives. The stack program reads it there and declares
the SealedSecret. No stack encryption is involved, because none is needed.

**The tool, not a reimplementation.** Sealing is a hybrid encryption format of
the sealed-secrets controller's own, so it goes through the pinned `kubeseal`
(mise.toml), which is the tool built for it; doing it here would be
hand-rolled cryptography that could disagree with the controller.

**A value is sealed to the committed certificate**
(`conventions.SEALING_CERTIFICATE`), the escrowed sealing key's newest
generation's, so a seal asks nothing of a cluster and runs as well before
there is one. That the controller opens what is sealed to it is `restore`'s
to hold, below.

**A seal is fresh every time.** `kubeseal` draws a session key per value, so
sealing the same plaintext twice gives two ciphertexts, and the write after a
re-run is a change to the committed file whatever was in it -- a repeated
`seal` of a value the cluster already holds included. That is accepted rather
than checked for: the ciphertext cannot be compared with the plaintext without
the cluster's private key, and a fresh ciphertext of the same value opens to
what the old one did, so the cost of a re-run is a diff and nothing else.

**The sealing key is the installation's, and the cluster holds what the
escrow holds** (credentials.md §2.2). It is an RSA key with a self-signed
certificate over it, of the kind the controller draws for itself
(`draw_key`), escrowed with its certificate as one value (`SealingKey`), and
the controller's own renewal is off, so it draws none beside it. The
controller reads its keys at its start from the Secrets in its namespace
labelled `KEY_LABEL=active`, and seals to the one whose certificate starts
latest. `restore_plan` decides what a cluster needs for that key to be the
escrow's newest generation: each generation written under a name of its own,
and every active key that starts later than that generation retired, since a
controller that started without the escrowed key drew it. An active key that
starts earlier is the legacy cluster's, carried by hand until the
decommission, and is left as it is. The key reaches the cluster through the
API server by a command (`Cluster`) rather than through a stack, because a
stack would hold it in configuration or state that every pull request's
preview opens.

**Whether a ciphertext opens is asked of `kubeseal` itself**, with a
generation's private key and `--recovery-unseal`, which runs the controller's
own unseal (`refusal`). That needs no cluster, so the property the escrow is
for -- what `main` holds opens under a key the escrow holds -- is checked from a
checkout and the kit alone.
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import json
import logging
import re
import subprocess as sp
import tempfile
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Protocol, cast

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pulumi.runtime import rpc
from ruamel.yaml import YAML

from kluster.lib import Refused
from kluster.lib import workstation as lib_workstation
from kluster.lib.secret import Secret

from ... import conventions
from . import pulumi_config

log = logging.getLogger(__name__)

#: The pinned tools (mise.toml).
KUBESEAL = 'kubeseal'
KUBECTL = 'kubectl'

#: Long enough for a call across the internet to the cluster's endpoint, short
#: enough that a cluster that does not answer fails the run rather than
#: holding it. Sealing is local and takes nothing like this.
TIMEOUT = 60

#: How long a restart of the controller may take to roll out: a new pod pulled,
#: started and ready, and the one it replaces gone. `kubectl rollout status`
#: waits on the rollout's own events and returns when it is done; this is the
#: bound past which the run stops rather than waits.
ROLLOUT_TIMEOUT = 300

#: The label the controller finds its keys by, and the two values a key carries
#: here. The controller lists its keys once, at its start, under
#: `KEY_LABEL=active` (sealed-secrets v0.41.2, `pkg/controller/main.go`,
#: `keySelector`), so a key labelled with any other value is outside that set;
#: `retired` is the value this side gives one it keeps in the namespace.
KEY_LABEL = 'sealedsecrets.bitnami.com/sealed-secrets-key'
ACTIVE = 'active'
RETIRED = 'retired'

#: The key the controller draws for itself, under its defaults: RSA of 4096
#: bits, and a certificate valid for ten years of 365 days
#: (sealed-secrets v0.41.2, `cmd/controller/main.go`, `--key-size` and `--key-ttl`).
KEY_SIZE = 4096
KEY_VALIDITY = dt.timedelta(days=10 * 365)

#: The name the certificate of a drawn key carries, as subject and issuer. It
#: is self-signed and nothing checks the name; it says whose key it is.
KEY_NAME = 'kluster sealing key'

#: The scope annotations a SealedSecret carries, as `kubeseal` and the
#: controller read them (sealed-secrets v0.41.2, `pkg/apis/sealedsecrets/v1alpha1`).
_SCOPE_ANNOTATION = 'sealedsecrets.bitnami.com/{scope}'

_PEM_BLOCK = '-----BEGIN {kind}-----'


def _now() -> dt.datetime:
    """The date a certificate is held to before anything is sealed to it, and a drawn key starts at."""
    return dt.datetime.now(dt.UTC)


class Kubeseal(Protocol):
    """How `kubeseal` is run: its arguments, and what it reads on standard input."""

    def __call__(self, args: Sequence[str], *, stdin: str | None) -> str: ...


class Kubectl(Protocol):
    """How `kubectl` is run: its arguments, what it reads on standard input, and how long it may take."""

    def __call__(self, args: Sequence[str], *, stdin: str | None, timeout: float) -> str: ...


class ToolRefused(pulumi_config.SlotRefused):
    """A pinned tool that ran and exited non-zero, as against one that could not be run at all.

    Its own type because one question here is answered by the exit status
    alone: whether a ciphertext opens under a key (`refusal`). A tool that is
    missing or did not finish answers nothing, and is refused as itself.
    """


def _run(tool: str, args: Sequence[str], *, stdin: str | None, timeout: float, withheld: bool = False) -> str:
    """Run `tool`, refusing with its error, or with its exit status alone where `withheld`."""
    try:
        proc = sp.run([tool, *args], input=stdin, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise pulumi_config.SlotRefused(
            f'{tool} is not on PATH; mise.toml pins it, so run under `mise x -- ...`'
        ) from exc
    except sp.TimeoutExpired as exc:
        raise pulumi_config.SlotRefused(f'{tool} did not finish within {timeout:g} seconds') from exc
    if proc.returncode != 0:
        said = '' if withheld else proc.stderr.strip()
        raise ToolRefused(f'{tool} refused: {said or f"exit {proc.returncode}"}')
    return proc.stdout


def run_kubeseal(args: Sequence[str], *, stdin: str | None) -> str:
    """Run the pinned `kubeseal`; a failure is a slot that would not take the value."""
    return _run(KUBESEAL, args, stdin=stdin, timeout=TIMEOUT)


def run_kubectl(args: Sequence[str], *, stdin: str | None, timeout: float = TIMEOUT) -> str:
    """Run the pinned `kubectl`; a failure is a cluster that would not take the change.

    A document on `stdin` holds a sealing key, which an error may quote, so
    such a failure names its exit status alone.
    """
    return _run(KUBECTL, args, stdin=stdin, timeout=timeout, withheld=stdin is not None)


def cluster_kubeconfig(physical: pulumi_config.Stack) -> str:
    """The kubeconfig `physical`'s state exports, refused where it exports none.

    Read out of state rather than out of a copy in another stack's
    configuration, because state is where the cluster's credential is
    generated and the copies follow it (credentials.md §3, the kubeconfig
    row). An export that is not a string, or is Pulumi's unknown sentinel --
    what an apply restricted by `--target` leaves for an export it skipped --
    is refused by name rather than handed to a tool as a file. A machine
    with no backend to reach `physical` in is refused before the stack is
    asked anything, as every `pulumi` run is (`pulumi_config.Stack.require_backend`),
    rather than told there is no cluster by whatever backend its environment
    names.
    """
    output = conventions.PHYSICAL_OUTPUTS.kubeconfig
    if not physical.exists():
        raise pulumi_config.SlotRefused(f'the `{physical.name}` stack has no state, so there is no cluster yet')
    value = physical.outputs().get(output)
    if value is None:
        raise pulumi_config.SlotRefused(
            f'the `{physical.name}` stack exports no `{output}`, so there is no cluster yet; its first `up` publishes one'
        )
    if not isinstance(value, str) or not value.strip():
        raise pulumi_config.SlotRefused(f'the `{physical.name}` stack output `{output}` is not a kubeconfig')
    if value == rpc.UNKNOWN:
        raise pulumi_config.SlotRefused(
            f"the `{physical.name}` stack exports `{output}` as Pulumi's unknown sentinel, which an apply "
            f'restricted by `--target` leaves behind; apply `{physical.name}` again with no targets'
        )
    return value


@contextlib.contextmanager
def private_file(name: str, content: str) -> Generator[Path]:
    """`content` in a file of its own, in a directory only this user can enter, removed on the way out.

    For a credential a tool reads from a path -- a kubeconfig, a private key --
    for the length of the calls that need it.
    """
    with tempfile.TemporaryDirectory(prefix='kluster-seal-') as directory:
        path = Path(directory) / name
        _ = path.write_text(content)
        path.chmod(0o600)
        yield path


def served_certificate(kubeconfig: Path, *, run: Kubeseal = run_kubeseal) -> str:
    """The certificate the cluster's controller seals to, fetched by `kubeseal` itself with the kubeconfig at `kubeconfig`."""
    log.info(
        'fetching the sealing certificate from %s/%s through the API server',
        conventions.SEALING_NAMESPACE,
        conventions.SEALING_CONTROLLER,
    )
    certificate = run(
        [
            '--fetch-cert',
            '--kubeconfig',
            str(kubeconfig),
            '--controller-name',
            conventions.SEALING_CONTROLLER,
            '--controller-namespace',
            conventions.SEALING_NAMESPACE,
        ],
        stdin=None,
    )
    if _PEM_BLOCK.format(kind='CERTIFICATE') not in certificate:
        raise pulumi_config.SlotRefused(f'{KUBESEAL} --fetch-cert printed no certificate')
    return certificate


def committed_certificate(path: Path) -> str:
    """The sealing key's certificate at `path`, PEM, refused by name where the checkout holds none."""
    try:
        certificate = path.read_text()
    except FileNotFoundError:
        raise pulumi_config.SlotRefused(
            f'no {path}, the certificate a value is sealed to: `credentials derived sealing-key generate` draws a '
            'sealing key and writes it, and `credentials derived sealing-key import` writes it for a key that '
            'exists; it is committed beside the generation it certifies'
        ) from None
    _ = _certificate(certificate, what=str(path))
    return certificate


@dataclass(frozen=True)
class Sealer:
    """Seals values to the committed certificate and writes them where their stack reads them.

    There is none without a certificate to seal to: a checkout that holds
    none (`committed_certificate`), and one that has expired, which
    `kubeseal` seals nothing to, are refused before anything is minted or
    asked for.
    """

    #: Opens a stack by name, as the run already opens every other one: the
    #: stack picks its own passphrase out of the run's environment.
    open_stack: Callable[[str], pulumi_config.Stack]
    certificate: Path = conventions.SEALING_CERTIFICATE
    run: Kubeseal = run_kubeseal

    def __post_init__(self) -> None:
        certificate = _certificate(committed_certificate(self.certificate), what=str(self.certificate))
        if (end := certificate.not_valid_after_utc) <= _now():
            raise pulumi_config.SlotRefused(
                f'{self.certificate}, the certificate a value is sealed to, expired at {end.isoformat()}: '
                '`credentials derived sealing-key generate --rotate` draws the next sealing key and writes its '
                'certificate there, and `credentials derived sealing-key restore` then gives a running cluster the key'
            )

    def stack(self, value: conventions.sealed.SealedValue) -> pulumi_config.Stack:
        """The stack that declares `value`, refused unless the state backend holds it.

        A seal fills a stack that is already there: creating one is that
        stack's own bring-up. Asked before anything is minted, so a refusal
        leaves nothing live at a provider, and before a console's steps are
        printed or a value is asked for, so a refusal costs the operator
        nothing made by hand. A machine with no backend to reach the stack in,
        or no passphrase to open it with, is refused before the backend is
        asked, as every `pulumi` run is (`pulumi_config.Stack.require_backend`).
        """
        log.info('checking the state backend for the %s stack the sealed %s is written into', value.stack, value.name)
        stack = self.open_stack(value.stack)
        if not stack.exists():
            raise pulumi_config.SlotRefused(
                f'the `{value.stack}` stack does not exist in the state backend, so it has no configuration to '
                f'write the sealed {value.name} into. {stack.restore_or_create}'
            )
        return stack

    def seal(self, value: conventions.sealed.SealedValue, data: Mapping[str, str]) -> dict[str, str]:
        """Each of `data`'s values sealed for `value`'s name, namespace and scope, by data key.

        `data` has to carry exactly the keys the row names: a key the program
        does not read is a ciphertext nothing opens, and a missing one is a
        Secret with a hole in it.
        """
        if set(data) != set(value.keys):
            raise pulumi_config.SlotRefused(
                f'{value.name} carries {", ".join(value.keys)}; this seal was given {", ".join(data)}'
            )
        sealed: dict[str, str] = {}
        for key in value.keys:
            log.info('sealing %s/%s %s, %s', value.namespace, value.name, key, value.scope.value)
            ciphertext = self.run(
                [
                    '--raw',
                    '--scope',
                    value.scope.value,
                    '--name',
                    value.name,
                    '--namespace',
                    value.namespace,
                    '--cert',
                    str(self.certificate),
                    '--from-file=/dev/stdin',
                ],
                stdin=data[key],
            ).strip()
            if not ciphertext:
                raise pulumi_config.SlotRefused(f'{KUBESEAL} printed nothing for {value.name} {key}')
            sealed[key] = ciphertext
        return sealed

    def write(self, value: conventions.sealed.SealedValue, sealed: Mapping[str, str]) -> None:
        """Write ciphertext already sealed for `value` into its stack, each at the path its row derives.

        The stack is found here again rather than handed in by a caller that
        found it earlier: every write is then held to a declaring stack that
        exists, whichever caller reaches it and whether or not it asked
        first, at the cost of one more `pulumi stack ls`.
        """
        stack = self.stack(value)
        for key in value.keys:
            stack.set_plain_at(value.path(key), sealed[key])
        log.info(
            'the %s stack holds the sealed %s; commit Pulumi.%s.yaml to publish it', stack.name, value.name, stack.name
        )

    def deliver(self, value: conventions.sealed.SealedValue, data: Mapping[str, str]) -> None:
        """Seal `data` for `value` and write it into its stack."""
        self.write(value, self.seal(value, data))


# -- the sealing key ------------------------------------------------------------------


#: One PEM block, its kind captured. Every block of a sealing key's escrowed
#: value is one of these, and anything outside them is refused.
_PEM = re.compile(r'-----BEGIN ([A-Z0-9 ]+)-----\n.*?\n-----END \1-----', re.S)


def _certificate(pem: str, *, what: str) -> x509.Certificate:
    try:
        return x509.load_pem_x509_certificate(pem.encode())
    except ValueError:
        raise pulumi_config.SlotRefused(f'{what} is not a PEM certificate') from None


def public_key(certificate: str) -> bytes:
    """The public key `certificate` certifies, as DER: what tells two sealing keys apart whatever their certificates say."""
    return (
        _certificate(certificate, what='the certificate')
        .public_key()
        .public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    )


def not_before(certificate: str) -> dt.datetime:
    """When `certificate` starts: the order in which the controller ranks its keys, the latest sealing."""
    return _certificate(certificate, what='the certificate').not_valid_before_utc


def same_certificate(one: str, other: str) -> bool:
    """Whether two PEM texts are the one certificate, however each is wrapped."""
    return _certificate(one, what='the certificate') == _certificate(other, what='the certificate')


@dataclass(frozen=True)
class SealingKey:
    """One generation of the sealing key: the certificate a value is sealed to, and the private key that opens it.

    Escrowed as one value, the certificate and then the key, each a PEM block
    (`value`), which is what the controller keeps in a key's Secret as
    `tls.crt` and `tls.key`. The certificate is public; the key opens every
    value sealed to it, so it does not print.
    """

    certificate: str
    key: Annotated[str, Secret] = field(repr=False, compare=False)

    @classmethod
    def parse(cls, value: str) -> SealingKey:
        """The key a value holds, refused unless it is one certificate and the RSA key it certifies.

        Nothing of the value is quoted in a refusal: it holds a private key.
        """
        blocks = [(found.group(1), found.group(0)) for found in _PEM.finditer(value)]
        if _PEM.sub('', value).strip():
            raise pulumi_config.SlotRefused('a sealing key is PEM blocks alone, and this holds something outside them')
        certificates = [block for kind, block in blocks if kind == 'CERTIFICATE']
        keys = [block for kind, block in blocks if kind.endswith('PRIVATE KEY')]
        if len(certificates) != 1 or len(keys) != 1 or len(blocks) != 2:
            raise pulumi_config.SlotRefused(
                f'a sealing key is one certificate and one private key; this holds {len(certificates)} '
                f'certificate(s), {len(keys)} private key(s) and {len(blocks) - len(certificates) - len(keys)} '
                'other block(s)'
            )
        try:
            private = serialization.load_pem_private_key(keys[0].encode(), password=None)
        except (ValueError, TypeError):
            raise pulumi_config.SlotRefused(
                'the private key of this sealing key does not load as an unencrypted PEM key'
            ) from None
        if not isinstance(private, rsa.RSAPrivateKey):
            raise pulumi_config.SlotRefused(
                'the private key of this sealing key is not RSA, the one kind the controller reads'
            )
        held = private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        if public_key(certificates[0]) != held:
            raise pulumi_config.SlotRefused(
                'the certificate of this sealing key certifies another key than the one beside it'
            )
        return cls(certificate=f'{certificates[0]}\n', key=f'{keys[0]}\n')

    @property
    def value(self) -> str:
        """The escrowed form: the certificate, then the key."""
        return f'{self.certificate}{self.key}'

    @property
    def not_before(self) -> dt.datetime:
        return not_before(self.certificate)


def draw_key(*, now: dt.datetime | None = None) -> str:
    """A new sealing key, of the kind the controller draws for itself, in its escrowed form (`SealingKey.value`).

    RSA of `KEY_SIZE` bits and a self-signed certificate valid for
    `KEY_VALIDITY` from now, as the controller's own are; the key in PKCS#1,
    as the controller writes its own.
    """
    key = rsa.generate_private_key(public_exponent=65537, key_size=KEY_SIZE)
    start = now if now is not None else _now()
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, KEY_NAME)])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + KEY_VALIDITY)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )
    return f'{certificate.public_bytes(serialization.Encoding.PEM).decode()}{pem.decode()}'


def key_secret_name(generation: int) -> str:
    """The Secret a generation is written to in the controller's namespace: one name per generation."""
    return f'sealing-key-generation-{generation}'


_KEY_SECRET_NAME = re.compile(r'sealing-key-generation-([1-9][0-9]*)\Z')


def generation_of(name: str) -> int | None:
    """The generation a Secret is named for (`key_secret_name`), or None for a name that is no generation's."""
    found = _KEY_SECRET_NAME.match(name)
    return int(found.group(1)) if found is not None else None


@dataclass(frozen=True)
class ClusterKey:
    """A sealing key the controller's namespace holds: its Secret's name, its label's value and its certificate."""

    name: str
    state: str
    certificate: str


@dataclass(frozen=True)
class Restore:
    """What a cluster needs for the escrow's newest generation to be the key it seals to."""

    #: The generations to write, each under `key_secret_name`, active.
    write: tuple[int, ...]
    #: The active keys to label `RETIRED`, by Secret name.
    retire: tuple[str, ...]

    @property
    def changes(self) -> bool:
        return bool(self.write or self.retire)


def restore_plan(generations: Mapping[int, str], cluster: Sequence[ClusterKey]) -> Restore:
    """What to write and what to retire, given each escrowed generation's certificate and the keys the cluster holds.

    A generation is written where no Secret of its name holds its
    certificate. One that does is left as it is, whatever its label, so a
    generation retired by hand stays retired. Every active key that starts
    later than the newest generation is retired: the controller seals to the
    latest, so such a key would take the newest generation's place, and it
    can only have been drawn by a controller that started without the
    escrowed key. An active key that starts earlier is left as it is; the
    legacy cluster's are of that kind.

    A Secret named for a generation the escrow here does not hold is
    refused rather than retired: it was written from an escrow ahead of
    this checkout's, and retiring it would take the newest generation out
    of the cluster.
    """
    if not generations:
        raise ValueError('a restore needs at least one generation')
    ahead = sorted(
        number for key in cluster if (number := generation_of(key.name)) is not None and number not in generations
    )
    if ahead:
        raise pulumi_config.SlotRefused(
            f'the cluster holds generation {", ".join(map(str, ahead))} of the sealing key, which this '
            "checkout's escrow lacks: the checkout is behind the escrow the cluster was restored from"
        )
    held = {key.name: key for key in cluster}
    write = tuple(
        number
        for number, certificate in sorted(generations.items())
        if (found := held.get(key_secret_name(number))) is None or not same_certificate(found.certificate, certificate)
    )
    start = not_before(generations[max(generations)])
    named = {key_secret_name(number) for number in generations}
    retire = tuple(
        sorted(
            key.name
            for key in cluster
            if key.state == ACTIVE and key.name not in named and not_before(key.certificate) > start
        )
    )
    return Restore(write=write, retire=retire)


#: What `Cluster.keys` asks `kubectl` to print of each key's Secret: its name,
#: its label's value and its certificate, and nothing of its private key. A
#: template that fails has `kubectl` print the whole list, every private key
#: in it included, so a Secret with no `data` prints a row without a
#: certificate rather than failing it.
_KEYS_TEMPLATE = (
    '{{range .items}}{{.metadata.name}} '
    f'{{{{index .metadata.labels "{KEY_LABEL}"}}}} '
    '{{with .data}}{{index . "tls.crt"}}{{end}}{{"\\n"}}{{end}}'
)

#: The field manager a key's server-side apply records, so the cluster says
#: which writer owns the Secret.
FIELD_MANAGER = 'kluster-credentials'


@dataclass(frozen=True)
class Cluster:
    """The controller's namespace, reached through the API server with `kubectl` under one kubeconfig file."""

    kubeconfig: Path
    run: Kubectl = run_kubectl

    def _kubectl(self, *args: str, stdin: str | None = None, timeout: float = TIMEOUT) -> str:
        return self.run(
            ['--kubeconfig', str(self.kubeconfig), '--namespace', conventions.SEALING_NAMESPACE, *args],
            stdin=stdin,
            timeout=timeout,
        )

    def keys(self) -> list[ClusterKey]:
        """Every Secret the namespace holds under `KEY_LABEL`, whatever its value, with its certificate."""
        log.info('listing the sealing keys in %s', conventions.SEALING_NAMESPACE)
        printed = self._kubectl('get', 'secrets', '--selector', KEY_LABEL, '--output', f'go-template={_KEYS_TEMPLATE}')
        found: list[ClusterKey] = []
        for line in printed.splitlines():
            # A Secret without a certificate, or a label without a value, leaves its field empty.
            name, state, encoded = line.split(' ', 2)
            try:
                certificate = base64.b64decode(encoded, validate=True).decode()
                _ = not_before(certificate)
            except (ValueError, pulumi_config.SlotRefused):
                raise pulumi_config.SlotRefused(
                    f'the sealing key {name} carries no certificate this run can read'
                ) from None
            found.append(ClusterKey(name=name, state=state, certificate=certificate))
        return found

    def write(self, name: str, key: SealingKey) -> None:
        """Write `key` as the active Secret `name`, by a server-side apply, which keeps no copy of it in an annotation."""
        log.info('writing %s into %s, labelled %s', name, conventions.SEALING_NAMESPACE, ACTIVE)
        manifest = {
            'apiVersion': 'v1',
            'kind': 'Secret',
            'type': 'kubernetes.io/tls',
            'metadata': {'name': name, 'namespace': conventions.SEALING_NAMESPACE, 'labels': {KEY_LABEL: ACTIVE}},
            'data': {
                'tls.crt': base64.b64encode(key.certificate.encode()).decode(),
                'tls.key': base64.b64encode(key.key.encode()).decode(),
            },
        }
        apply = ('apply', '--server-side', '--field-manager', FIELD_MANAGER, '--filename', '-')
        try:
            _ = self._kubectl(*apply, stdin=json.dumps(manifest))
        except Refused as exc:
            raise pulumi_config.SlotRefused(
                f'writing {name} into {conventions.SEALING_NAMESPACE} failed: {exc}. Anything `{KUBECTL}` printed '
                f'is withheld, since it may quote the key. `{KUBECTL} --kubeconfig {lib_workstation.kubeconfig()} '
                f'--namespace {conventions.SEALING_NAMESPACE} get secrets` says whether the cluster answers; once it '
                'does, run this again, which writes what is missing'
            ) from exc

    def retire(self, name: str) -> None:
        """Label the key `name` `RETIRED`: it stays in the namespace, out of the set the controller reads."""
        log.info('labelling %s %s', name, RETIRED)
        _ = self._kubectl('label', 'secret', name, f'{KEY_LABEL}={RETIRED}', '--overwrite')

    def controller_runs(self) -> bool:
        """Whether the controller's Deployment exists: before the first apply that installs it, it does not."""
        printed = self._kubectl(
            'get', 'deployment', conventions.SEALING_CONTROLLER, '--ignore-not-found', '--output', 'name'
        )
        return bool(printed.strip())

    def restart_controller(self) -> None:
        """Restart the controller, which reads its keys at its start, and wait for the rollout to finish."""
        deployment = f'deployment/{conventions.SEALING_CONTROLLER}'
        log.info('restarting %s, which reads its keys at its start', deployment)
        _ = self._kubectl('rollout', 'restart', deployment)
        log.info('waiting for the restart to roll out (usually under a minute, at most %d seconds)', ROLLOUT_TIMEOUT)
        _ = self._kubectl(
            'rollout', 'status', deployment, f'--timeout={ROLLOUT_TIMEOUT}s', timeout=ROLLOUT_TIMEOUT + TIMEOUT
        )


@dataclass(frozen=True)
class Ciphertext:
    """One sealed ciphertext a stack file holds: the stack, the value's name and data key, and the ciphertext."""

    stack: str
    name: str
    key: str
    value: str = field(repr=False)

    def __str__(self) -> str:
        return f'{self.stack} {conventions.sealed.CONFIG_KEY}.{self.name}.{self.key}'


def committed_ciphertexts(directory: Path) -> list[Ciphertext]:
    """Every sealed ciphertext the stack files in `directory` hold under `conventions.sealed.CONFIG_KEY`.

    Read from the files rather than through `pulumi`: a sealed value is
    plain, so reading one needs neither a backend nor a passphrase.
    """
    yaml = YAML(typ='safe')
    # ruamel.yaml ships no annotation for what `load` returns; each document
    # is narrowed below, as any parsed document is.
    project: object = yaml.load((directory / 'Pulumi.yaml').read_text())  # pyright: ignore[reportUnknownMemberType]
    name = cast('dict[str, object]', project).get('name') if isinstance(project, dict) else None
    if not isinstance(name, str) or not name:
        raise pulumi_config.SlotRefused(f'the Pulumi.yaml in {directory} names no project')
    found: list[Ciphertext] = []
    for path in sorted(directory.glob('Pulumi.*.yaml')):
        stack = path.name.removeprefix('Pulumi.').removesuffix('.yaml')
        document: object = yaml.load(path.read_text())  # pyright: ignore[reportUnknownMemberType]
        config = cast('dict[str, object]', document).get('config') if isinstance(document, dict) else None
        held = cast('dict[str, object]', config).get(f'{name}:{conventions.sealed.CONFIG_KEY}') if config else None
        if held is None:
            continue
        if not isinstance(held, dict):
            raise pulumi_config.SlotRefused(
                f'{path.name} holds {conventions.sealed.CONFIG_KEY} as something other than a mapping'
            )
        for value, keys in cast('dict[str, object]', held).items():
            if not isinstance(keys, dict):
                raise pulumi_config.SlotRefused(
                    f'{path.name} holds {value} as something other than a mapping of data keys'
                )
            for key, ciphertext in cast('dict[str, object]', keys).items():
                if not isinstance(ciphertext, str):
                    raise pulumi_config.SlotRefused(
                        f'{path.name} holds {value}.{key} as something other than a ciphertext'
                    )
                found.append(Ciphertext(stack=stack, name=str(value), key=str(key), value=ciphertext))
    return found


def ported(ciphertexts: Sequence[Ciphertext]) -> list[Ciphertext]:
    """Those of `ciphertexts` that no census row places in the stack holding them: each was ported from the legacy cluster."""
    rows = conventions.sealed.VALUES
    return [each for each in ciphertexts if (row := rows.get(each.name)) is None or row.stack != each.stack]


def refusal(
    ciphertext: Ciphertext, sealed: conventions.sealed.SealedValue, key_file: Path, *, run: Kubeseal = run_kubeseal
) -> str | None:
    """None where `ciphertext` opens with the private key in `key_file`, as the Secret its census row `sealed` names; else why not.

    Asked of `kubeseal --recovery-unseal`, which runs the controller's own
    unseal over a SealedSecret: the one this builds for the row, with its
    name, its namespace and the annotation of its scope, which together are
    what the ciphertext is bound to. The Secret it prints holds the plaintext,
    and is dropped unread: the exit status is the answer. A refusal's text
    is `kubeseal`'s error, which holds no plaintext, so a ciphertext sealed to
    another key reads apart from a key file the tool could not read.
    """
    annotations = (
        {}
        if sealed.scope is conventions.sealed.SealingScope.STRICT
        else {_SCOPE_ANNOTATION.format(scope=sealed.scope.value): 'true'}
    )
    metadata = {'name': sealed.name, 'namespace': sealed.namespace, 'annotations': annotations}
    manifest = {
        'apiVersion': 'bitnami.com/v1alpha1',
        'kind': 'SealedSecret',
        'metadata': metadata,
        'spec': {'encryptedData': {ciphertext.key: ciphertext.value}, 'template': {'metadata': metadata}},
    }
    try:
        _ = run(['--recovery-unseal', '--recovery-private-key', str(key_file)], stdin=json.dumps(manifest))
    except ToolRefused as exc:
        return str(exc)
    return None


__all__ = (
    'ACTIVE',
    'KEY_LABEL',
    'KUBECTL',
    'KUBESEAL',
    'RETIRED',
    'Ciphertext',
    'Cluster',
    'ClusterKey',
    'Kubectl',
    'Kubeseal',
    'Restore',
    'Sealer',
    'SealingKey',
    'ToolRefused',
    'cluster_kubeconfig',
    'committed_certificate',
    'committed_ciphertexts',
    'draw_key',
    'key_secret_name',
    'not_before',
    'ported',
    'private_file',
    'public_key',
    'refusal',
    'restore_plan',
    'run_kubectl',
    'run_kubeseal',
    'same_certificate',
    'served_certificate',
)
