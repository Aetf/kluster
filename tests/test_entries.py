"""The seed register's own rules, and the commands that read it without a kit.

What a §2 row must be: an entry one group deep, an identifier that is never
blank, no kit row the escrow also holds, and the Cloudflare console text asking
for both of the seed's permissions. Which kind of row a member is -- minted,
console-made, or the recovery key that alone mints nothing -- is its
declaration's to say (`entries`), and a row whose fields contradict its kind
is refused there. Beside them, the root listing that needs no kit, and the
console-only `create` that stops with its console steps. That every register
row has a command is the tree's own construction: `cli.build_parser` builds a
member's leaves from its row.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kluster.scripts.credentials import cloudflare, entries, escrow, masters
from kluster.scripts.credentials.cli import main
from kluster.scripts.credentials.kdbx import KdbxStore


def test_every_seed_lives_one_group_deep() -> None:
    for seed in entries.SEEDS.values():
        assert seed.entry.count('/') == 1


def test_no_seed_leaves_its_identifier_empty() -> None:
    # UserName always holds the public half, so the field is never a secret
    # and never blank.
    for seed in entries.SEEDS.values():
        assert seed.identifier


@pytest.mark.parametrize(
    ('kind', 'console', 'mints_own_successor'),
    [
        # A console-made seed with no steps: a rotation would stop for a visit
        # it cannot describe.
        pytest.param('console', '', False, id='console-without-steps'),
        # Steps on a seed its platform mints, or on the recovery key: a walk
        # would print a console visit nobody has to make.
        pytest.param('minted', 'a console → a page.', False, id='minted-with-steps'),
        pytest.param('recovery', 'a console → a page.', False, id='recovery-with-steps'),
        # A successor minted by a seed whose platform cannot mint one.
        pytest.param('console', 'a console → a page.', True, id='console-minting-its-successor'),
        pytest.param('recovery', '', True, id='recovery-minting-its-successor'),
    ],
)
def test_a_row_whose_fields_contradict_its_kind_is_refused_where_it_is_declared(
    kind: entries.Kind, console: str, mints_own_successor: bool
) -> None:
    with pytest.raises(ValueError, match='example'):
        _ = entries.Seed(
            member='example',
            title='Example',
            identifier='its id',
            kind=kind,
            mints='a credential',
            mints_own_successor=mints_own_successor,
            console=console,
        )


def test_nothing_the_escrow_holds_is_also_a_kit_row() -> None:
    # The membership rule from its expensive side. A credential with two homes
    # makes the kit's own rotation owe a redelivery to whatever reads the other
    # copy, which is precisely what stops a kit from being rotatable on its own
    # schedule. The rows that carry a kit address are exactly the ones a kit
    # may still hold, so declaring one in this table again is what this
    # catches.
    held = {seed.entry for seed in entries.SEEDS.values()}
    addressed = {
        row.origin.kit.entry
        for row in escrow.register().values()
        if isinstance(row.origin, escrow.Console) and row.origin.kit is not None
    }

    assert addressed
    assert not addressed & held


def test_the_cloudflare_console_text_asks_for_both_of_the_seed_s_permissions() -> None:
    console = entries.SEEDS['cloudflare'].console

    # The console text is the only instruction the operator gets, and the seed
    # is used for two things: minting tokens and resolving zone names to the
    # ids a minted policy carries. A text naming only the first mints a seed
    # that adoption refuses.
    assert 'API Tokens → Edit' in console
    assert cloudflare.ZONE_VISIBILITY_PERMISSION in console


def test_listing_the_roots_needs_no_kit_and_prints_no_value(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv('KLUSTER_KDBX', raising=False)

    def held(_account: str) -> str | None:
        return 'a-secret'

    monkeypatch.setattr('kluster.scripts.credentials.kdbx.remembered', held)

    assert main(['root', 'ls']) == 0

    printed = capsys.readouterr().out
    assert 'a-secret' not in printed
    for member in masters.ROOTS:
        assert member in printed


def test_a_row_no_api_can_create_stops_rather_than_inventing_one(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No API can create the Cloudflare seed, so the tree still carries the
    # command and the command still stops -- with the console steps, not with a
    # stack trace.
    kit = KdbxStore.create(tmp_path / 'kit.kdbx', 'pw')

    def no_token(prompt: str = '') -> str:
        return 'pw' if kit.path.name in prompt else ''

    monkeypatch.setattr('getpass.getpass', no_token)

    assert main(['--kdbx', str(kit.path), 'seed', 'cloudflare', 'create']) == 1
    for line in entries.SEEDS['cloudflare'].console.splitlines():
        assert line.strip() in caplog.text
