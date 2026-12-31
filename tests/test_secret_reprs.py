"""No record prints a field it marks as a secret.

A dataclass gets a repr for free, and the free one prints every field. That is
one `%r` in a log line, or one `assert a == b` between two of them that pytest
then renders, away from putting a live credential into a transcript that
outlives the run — and a transcript is exactly where a credential cannot be
retired from, because nobody knows it is there.

What protects a secret field is two annotations, and neither covers for the
other. `field(repr=False)` keeps the value out of the repr, which is what a
log line's `%r` prints and what a failed assertion's first line prints for
each side. That is all it does: it keeps the value out of a log line, not out
of an assertion diff. Pytest explains a failed `==` between two dataclasses
of one type by drilling into every field that takes part in the comparison —
`compare=True`, the default — whatever its repr, and prints each one that
differs as `field: <left> != <right>`. `field(compare=False)` is what keeps a
secret out of that half.

Both are annotations and therefore forgettable. What makes forgetting either
fail is the marker a secret field is declared with, `Annotated[<its type>,
Secret]` (`kluster.lib.secret`): every marked field of every record in the
package is held to both here, the fields read off the marker rather than off a
list, and the leak checks below put the secret sentinel in exactly those
fields before printing the record. What the marker cannot catch is a
credential in a field nobody marked, and that residual is stated where the
marker is declared.

**Out of comparison means that two records differing only in a secret are
equal and hash alike**: a set or a mapping keyed by them keeps one of two
credentials, and a record whose only unhashable field is a secret mapping
hashes instead of refusing. So none of them is compared by value, kept in a
set, used as a mapping key or cached over, and no record is named as an
exception: every marked field is held to both annotations. A test that
compares two of them compares their public fields, and a test that has to know
which secret a record carries reads the field itself, as the SSH provider's
tests read the key a session opened with. A record declared with `eq=False` —
`pki.Authority` — is held to the rule all the same: pytest drills into a
dataclass whose `__eq__` is `object`'s exactly as into a generated one.

**A record is a dataclass, a `NamedTuple` or a `TypedDict`**, which is the set
of constructs that print their contents: everything else inherits `object`'s
repr and discloses nothing but a type and an address. Only the first of the
three can hide a field, so the rule for the other two is not an annotation but
a prohibition — a `NamedTuple` or a `TypedDict` may carry no secret at all, and
one that marks a field fails here.

**A field typed `pulumi.Input[str]` is classified by what it holds, not by the
`Output` it holds in production.** An `Output`'s repr discloses nothing, but
the type promises nothing about arriving as one — a test hands over the
literal — so a field of that type carrying a credential is hidden like any
other. `routing`, `container` and `k8s` mark theirs: the session password, a
mounted file's contents, an initial state's contents, the ACME token, and a
produced Secret's own data.

**A field that holds a library's object is classified by what the object
holds, not by what it prints**, as `pki.Authority`'s key is. An unlocked
`PyKeePass`, which `kdbx` keeps, holds the master password, and an SDK client
holds the key it signs with: OCI's in `oci_iam` and `oci_recovery`, Anthropic's
in the model gates. Each prints only its type and address, and each is marked.
OCI's clients in `monitoring.state_backend_checkpoint.Clients` hold a key as
well and are not marked: that module runs in an image without `kluster`, so it
cannot import the marker. Such a field is filled with the kind of value it
holds in production wherever that value prints what it carries, and with the
bare sentinel where it does not (`SHAPED`).

**A field that holds a record is classified by what that record prints**, in
its repr and in pytest's explanation of a comparison, not by what it holds:
`pulumi_config.Stack` carries the stack passphrase through a
`BackendEnvironment` that keeps the function that finds it out of both, and
the last two tests here pin that mechanism.
The one exception is a field that tells a reader of the record nothing, and so
is kept out of the repr and out of comparison whatever it holds. Such a field
is classified by what it holds. `slots.Context` keeps what a command opened in
such fields, and marks each of them: the forge, the escrow and the backend
environment carry a credential, and the refusals beside them are keyed by the
whole URL of the backend that gave them, which can carry a password. The
escrow a drill's `steps.Sitting` holds is another.
"""

from __future__ import annotations

import dataclasses
import importlib
import pkgutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Annotated, Any, NamedTuple, TypedDict, cast, final, is_typeddict

import pulumi
import pytest

import kluster
from kluster.lib.secret import Secret, marked
from kluster.scripts.credentials import (
    b2,
    escrow,
    github_secrets,
    kdbx,
    oci_iam,
    pulumi_config,
    slots,
)

#: The sentinel written into every marked field of every record built below, and looked for
#: in the repr. Distinctive because the assertion that it is *absent* is only
#: worth anything if a value that shape could not have arrived by accident.
SECRET = 'SECRET-fbb1a7-MUST-NOT-BE-PRINTED'

#: Written into every field that is not a secret, so that a repr which prints
#: nothing at all cannot pass by saying nothing.
PUBLIC = 'public-fbb1a7'


@final
@dataclass(frozen=True)
class Record:
    """One record under test: every field it has, and the subset it may not print, read off the marker."""

    cls: type
    #: Every field of the record, in declaration order.
    names: tuple[str, ...]
    #: The marked subset.
    secrets: tuple[str, ...]

    @property
    def id(self) -> str:
        """The record's dotted path under `kluster`, which is what a failure names."""
        return f'{self.cls.__module__.removeprefix(f"{kluster.__name__}.")}.{self.cls.__qualname__}'


def _kind(cls: type) -> str:
    """Which of the three constructs `cls` is, or `''` if it is none of them.

    Recognized by what makes each one at runtime rather than by a base class: a
    `NamedTuple` is a tuple subclass carrying `_fields`, and a `TypedDict` has
    no base class left to test against by the time it is a class.
    """
    if is_typeddict(cls):
        return 'TypedDict'
    named_fields: object = getattr(cls, '_fields', None)
    if isinstance(named_fields, tuple) and issubclass(cls, tuple):
        return 'NamedTuple'
    # Last, because the type checker reads a negative `is_dataclass` as having
    # narrowed the class away and the checks above then take an unknown.
    return 'dataclass' if dataclasses.is_dataclass(cls) else ''


def _declared(module: ModuleType) -> set[type]:
    """The records this module defines, imports excluded."""
    return {
        value
        for value in vars(module).values()
        if isinstance(value, type) and _kind(value) and value.__module__ == module.__name__
    }


def _field_names(cls: type) -> tuple[str, ...]:
    """Every field of a record, in declaration order, whichever construct it is."""
    match _kind(cls):
        case 'TypedDict':
            annotations: dict[str, object] = dict(cls.__annotations__)
            return tuple(annotations)
        case 'NamedTuple':
            return cast('tuple[str, ...]', cls._fields)
        case _:
            return tuple(spec.name for spec in dataclasses.fields(cls))


def _marked(cls: type) -> tuple[str, ...]:
    """The fields of a record that carry the marker (`kluster.lib.secret.marked`), in declaration order."""
    secrets = marked(cls)
    return tuple(name for name in _field_names(cls) if name in secrets)


def _hidden(cls: type) -> set[str]:
    """The fields a dataclass keeps out of its repr."""
    return {spec.name for spec in dataclasses.fields(cls) if not spec.repr}


def _uncompared(cls: type) -> set[str]:
    """The fields a dataclass leaves out of its equality, and so out of pytest's diff of two of it."""
    return {spec.name for spec in dataclasses.fields(cls) if not spec.compare}


def _package() -> tuple[ModuleType, ...]:
    """Every module of `kluster`, imported.

    Imported by name rather than through the walk's own import, which drops a
    subpackage that fails to import without a word: a module that does not
    import fails here, by name, instead of leaving its records unchecked. A
    `__main__` would run its program on import, and is left out.
    """
    return tuple(
        importlib.import_module(info.name)
        for info in pkgutil.walk_packages(kluster.__path__, f'{kluster.__name__}.')
        if info.name.rsplit('.', 1)[1] != '__main__'
    )


@pytest.fixture(scope='module')
def marked_records() -> list[Record]:
    """Every record in the package that carries the marker on at least one field, with the marked fields as its secrets.

    A fixture and no parametrization, which would have every worker of the
    suite import the whole package and read each of its records to collect.
    A walk that reached no module would leave every case over them to pass.
    """
    records = sorted(
        (
            Record(cls, _field_names(cls), secrets)
            for module in _package()
            for cls in _declared(module)
            if (secrets := _marked(cls))
        ),
        key=lambda record: record.id,
    )
    assert records, 'no record in the package carries the marker'
    return records


#: The secret fields filled with the kind of value they hold in production, the
#: sentinel inside it, rather than with the bare sentinel. What the tests that
#: fill a record measure is whether the annotations keep a field's printed form
#: out, so a field is filled this way when its production value prints what it
#: carries: a dict prints every entry, and an SDK model prints every attribute.
#:
#: `KdbxStore._db` is the field that keeps the bare sentinel, and the reason is
#: the same measurement. Its production value is a `PyKeePass`, which prints a
#: type and an address, and pytest explains a differing field holding one by
#: that repr alone: it reads the attributes of dataclasses, attrs classes and
#: named tuples, and of nothing else. Filled with a database, or with a
#: stand-in carrying a `password` attribute, the row would pass with both
#: annotations removed.
#: `test_an_unlocked_kit_prints_no_password` builds
#: a real unlocked store and holds what this row rests on, that the store keeps
#: the password as `.password`; it passes with both of `_db`'s annotations
#: removed, because the real object prints no password either way, so the row
#: filled with the bare sentinel is what fails when either annotation is dropped.
SHAPED: dict[tuple[type, str], Callable[[str], object]] = {}


def _filled(record: Record, side: str = '') -> object:
    """One instance of the record with a sentinel in every field, built past its constructor.

    Assigned rather than constructed because what is under test is the repr
    and pytest's explanation of a comparison, which read attributes and
    nothing else: a constructor would demand certificates, sessions and OCIDs
    of the right shape from every record here, and none of that would make the
    assertion stronger.

    `side` is appended to every sentinel, so that two instances built with two
    sides differ in every field and a comparison of them has something to
    report in each. A field `SHAPED` names gets its sentinel inside the value
    that table builds.
    """
    # `cast` because `object.__new__` is typed against `type[Self]`, and the
    # record holds plain `type`: what comes back is an instance either way.
    instance = cast('object', object.__new__(record.cls))
    for field_name in record.names:
        sentinel = (SECRET if field_name in record.secrets else PUBLIC) + side
        shape = SHAPED.get((record.cls, field_name))
        object.__setattr__(instance, field_name, sentinel if shape is None else shape(sentinel))
    return instance


def _explained(config: pytest.Config, left: object, right: object) -> str:
    """What pytest reports for a failed `left == right`, whole.

    The hook a rewritten `assert` calls to explain a failed comparison, called
    directly, so that the case holds the text rather than a failure. The hook
    cuts its own explanation short below an assertion verbosity of 2 unless it
    detects CI, and a secret printed below the cut would then pass here and
    print on CI. So it is called at 2, the `-vv` at which pytest truncates
    nothing wherever it runs and explains the most it ever does: the
    explanation read is the fullest any reader is shown.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(config.option, 'verbose', 2)
        # A `verbosity_assertions` setting overrides the global level; under
        # one below 2 the explanation read here would be the truncated one.
        assert config.get_verbosity(pytest.Config.VERBOSITY_ASSERTIONS) >= 2, 'the explanation would be truncated'
        answers = cast(
            'list[list[str]]', config.hook.pytest_assertrepr_compare(config=config, op='==', left=left, right=right)
        )
    return '\n'.join(line for answer in answers for line in answer)


@final
@dataclass(frozen=True)
class _MarkedRecord:
    """A dataclass declaring the marker in each form the reader has to find it in, beside a field without it."""

    plain: str
    outermost: Annotated[str, Secret]
    pulumi_facing: Annotated[pulumi.Input[str], Secret]
    optional: Annotated[str, Secret] | None
    nested: Mapping[str, Annotated[str, Secret]]


class _MarkedTuple(NamedTuple):
    """A `NamedTuple` declaring the marker, which keeps its annotations as forward references."""

    plain: str
    outermost: Annotated[str, Secret]


class _MarkedDict(TypedDict):
    """A `TypedDict` declaring the marker, which keeps its annotations as forward references."""

    plain: str
    outermost: Annotated[str, Secret]


@final
@dataclass(frozen=True)
class _MarkedDownstream(escrow.Vault):
    """A record outside the package subclassing a marked one, as a test's double of it is."""

    note: str


@pytest.mark.parametrize(
    ('cls', 'marked'),
    [
        (_MarkedRecord, ('outermost', 'pulumi_facing', 'optional', 'nested')),
        (_MarkedTuple, ('outermost',)),
        (_MarkedDict, ('outermost',)),
        (_MarkedDownstream, ('identity',)),
    ],
    ids=['dataclass', 'NamedTuple', 'TypedDict', 'subclass outside the package'],
)
def test_the_marker_is_read_wherever_a_field_declares_it(cls: type, marked: tuple[str, ...]) -> None:
    """The reader every case below is driven by, on records declaring the marker in every form it takes.

    A form the reader missed would drop its fields out of `marked_records`
    without a word, and every case over those would then pass by never seeing them.
    """
    assert _marked(cls) == marked


def test_every_marked_field_is_out_of_the_repr_and_out_of_comparison(marked_records: list[Record]) -> None:
    """The relation the marker exists for, held against every marked field in the package.

    The fields come off the marker, so there is no list to keep: a field is
    held here from the commit that marks it. A `NamedTuple` or a `TypedDict`
    has no per-field repr control, so one that marks a field is refused the
    field rather than held to annotations it cannot carry.
    """
    for record in marked_records:
        kind = _kind(record.cls)
        assert kind == 'dataclass', (
            f'{record.id} is a {kind} and cannot keep a field out of its repr: '
            f'carry {", ".join(record.secrets)} in a dataclass instead'
        )
        printed = sorted(set(record.secrets) - _hidden(record.cls))
        compared = sorted(set(record.secrets) - _uncompared(record.cls))

        assert not printed, f'{record.id} prints {", ".join(printed)}: declare it field(repr=False)'
        assert not compared, f'{record.id} compares {", ".join(compared)}: declare it field(compare=False)'


def test_a_filled_record_prints_none_of_its_secrets(marked_records: list[Record]) -> None:
    """The property itself, measured on a repr rather than inferred from an annotation."""
    for record in marked_records:
        if _kind(record.cls) != 'dataclass':
            # Nothing to measure: the case above forbids the secret outright, and
            # neither of the other two constructs can be built past its constructor
            # the way `_filled` builds a dataclass.
            continue
        instance = _filled(record)
        printed = repr(instance)

        # The record was actually filled, with a value that prints its secret: an
        # assertion that a sentinel is absent from a repr proves nothing if the
        # sentinel never reached the object, or reached it in a form that prints
        # nothing.
        for field_name in record.secrets:
            assert SECRET in repr(getattr(instance, field_name)), f'{record.id}.{field_name} was not filled'
        assert SECRET not in printed, f'{record.id} prints a secret: {printed}'
        assert PUBLIC in printed or not set(record.names) - set(record.secrets), (
            f'{record.id} prints nothing at all, so the assertion above is vacuous'
        )


def test_a_failed_comparison_of_two_filled_records_prints_none_of_their_secrets(
    pytestconfig: pytest.Config, marked_records: list[Record]
) -> None:
    """The property itself, measured on pytest's explanation rather than inferred from an annotation."""
    for record in marked_records:
        if _kind(record.cls) != 'dataclass':
            continue
        explained = _explained(pytestconfig, _filled(record, '-left'), _filled(record, '-right'))

        assert SECRET not in explained, f'{record.id} prints a secret in a failed comparison:\n{explained}'
        if set(record.names) - set(record.secrets) - _uncompared(record.cls):
            assert f'{PUBLIC}-left' in explained, (
                f'{record.id} explains no differing field at all, so the assertion above is vacuous:\n{explained}'
            )


def test_an_unlocked_kit_prints_no_password(pytestconfig: pytest.Config, tmp_path: Path) -> None:
    """The library object behind `_db`, built by its library rather than filled.

    An unlocked `PyKeePass` holds the master password as `.password`. It is
    checked to hold it before its record is checked not to print it, so the
    case does not pass by the secret never having arrived.
    """
    kit = kdbx.KdbxStore.create(tmp_path / 'kit.kdbx', SECRET)
    other = kdbx.KdbxStore.create(tmp_path / 'other.kdbx', f'{SECRET}-other')
    database: Any = kit._db  # pyright: ignore[reportPrivateUsage]

    assert database.password == SECRET, 'the store was not unlocked with the password'
    assert SECRET not in repr(kit)
    explained = _explained(pytestconfig, kit, other)
    assert SECRET not in explained, explained
    assert 'other.kdbx' in explained, 'the explanation reached the path, which is what tells two kits apart'


def test_a_record_that_carries_another_prints_no_secret_of_the_inner_one(pytestconfig: pytest.Config) -> None:
    """Nesting is covered by the inner record's own repr and comparison, and that is the whole mechanism.

    `MintedKey` and `_SeedSession` are pairs whose halves are the credentials:
    neither hides a field of its own, and neither needs to, because the repr it
    builds is made of the reprs beneath it, and pytest explains a differing
    inner record by drilling into that record's own compared fields. Worth
    pinning because the alternative design — hiding the *containing* field —
    would look equally correct and would hide the identifiers a refusal is read
    by.
    """
    minted = b2.MintedKey(
        session=b2.Session(account_id='account', api_url='https://api.example', token=SECRET),
        app_key=b2.AppKey(key_id='key-id', key=SECRET),
    )
    seeded = oci_iam._SeedSession(  # pyright: ignore[reportPrivateUsage]
        iam=oci_iam.Iam(tenancy='ocid1.tenancy.oc1..account', identity=object(), caller='ocid1.user.oc1..seed'),
        row=oci_iam.SeedRow(tenancy='ocid1.tenancy.oc1..account', user='ocid1.user.oc1..seed', private_key=SECRET),
    )

    assert SECRET not in repr(minted)
    assert 'key-id' in repr(minted), 'the id still prints: it is what a console listing is matched against'
    assert SECRET not in repr(seeded)
    assert 'ocid1.user.oc1..seed' in repr(seeded), 'the OCIDs still print: they say which kit is open'

    rotated = b2.MintedKey(
        session=b2.Session(account_id='account', api_url='https://api.example', token=f'{SECRET}-rotated'),
        app_key=b2.AppKey(key_id='rotated-key-id', key=f'{SECRET}-rotated'),
    )
    explained = _explained(pytestconfig, minted, rotated)

    assert SECRET not in explained, explained
    assert 'rotated-key-id' in explained, 'the explanation reached the inner record, where the key is'


def test_a_context_prints_neither_the_token_nor_the_passphrase_it_reaches() -> None:
    """The two records a push reaches everything through, by the same mechanism.

    `slots.Context` is what every row's push is handed, and `pulumi_config.Stack`
    is what a config push runs as: one carries the forge's admin token, the
    `github` stack's config secret (framework/github.md §1), the other the
    passphrase that opens every stack's committed configuration.
    The context opens the forge only when a row needs it and keeps what it
    opened, so it is read once here before the context is printed, and the
    forge is printed on its own as well: the inner record's own repr is the
    mechanism for it as for the stack's environment, so this is where a
    regression in either inner record would show first.
    """
    environment = pulumi_config.BackendEnvironment(
        passphrase=lambda: SECRET, url='https://backend.example', operator=lambda: SECRET
    )
    context = slots.Context(
        open_forge=lambda: github_secrets.Forge(token=SECRET),
        open_vault=lambda: cast('escrow.Vault', object()),
        open_environment=lambda: environment,
        project=Path('.'),
    )
    stack = pulumi_config.Stack(name='dns', directory=Path('.'), environment=environment)

    assert context.forge.token == SECRET and stack.environment.stack_passphrase() == SECRET, (
        'the records were not filled'
    )
    assert SECRET not in repr(context)
    assert SECRET not in repr(context.forge)
    assert SECRET not in repr(stack)
    assert 'https://backend.example' in repr(stack), 'the URL still prints: it says which backend a run opened'
