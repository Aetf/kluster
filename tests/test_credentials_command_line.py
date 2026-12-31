"""A secret given to `credentials` in the wrong place is refused, and is not in what the command prints.

Every option that names a file is walked off the real parser, so that of a
row added later is covered without an edit here.
"""

from __future__ import annotations

import logging
import types
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from credentials_command_tree import leaves, parse, tree

from kluster.lib import command_line
from kluster.scripts.credentials import cli

#: What must not come back, in the form of a personal access token.
SECRET = 'ghp_0123456789abcdefghijABCDEFGHIJ012345'

SUFFIX = '-file'


class FileOption(NamedTuple):
    """One option that names a file, and the shortest command line that runs the leaf it is on."""

    argv: list[str]
    flag: str


def file_options() -> list[FileOption]:
    """Every `-file` option of the tree; none found fails the collection, since a walk over none passes."""
    parser = cli.build_parser()
    parsers = dict(tree(parser))
    found = [
        FileOption(argv, flag)
        for argv in leaves(parser)
        for action in parsers[parse(argv, parser).leaf]._actions
        for flag in action.option_strings
        if flag.endswith(SUFFIX)
    ]
    assert found, f'no command takes a `{SUFFIX}` option, so the walk over them holds nothing'
    return found


def _stand_in(**attributes: Any) -> Any:
    """In place of a class of the program: calling it with anything gives an object with these attributes."""

    def make(*_args: Any, **_kwargs: Any) -> Any:
        return types.SimpleNamespace(**attributes)

    return make


def _nothing(*_args: Any, **_kwargs: Any) -> None:
    return None


@pytest.fixture(autouse=True)
def nothing_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    """What a `record` opens before it reads its file: a kit, an escrow and a stack, none of them real."""
    monkeypatch.setattr(cli.kdbx.KdbxStore, 'from_env', _stand_in())
    monkeypatch.setenv(cli.kdbx.PATH_ENV, 'no-kit.kdbx')
    monkeypatch.setattr(cli.escrow.Vault, 'open', _stand_in())
    monkeypatch.setattr(cli.lifecycle, 'environment', _stand_in())
    monkeypatch.setattr(
        cli.pulumi_config,
        'Stack',
        _stand_in(name='a-stack', require_backend=_nothing, require_passphrase=_nothing),
    )
    monkeypatch.setattr(cli.sealing, 'Sealer', _stand_in(stack=_nothing))
    # A row of two fields asks for the one that the command line does not name.
    monkeypatch.setattr('getpass.getpass', lambda _prompt='': 'typed')


def _refused(argv: list[str], capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture) -> str:
    """What `credentials` prints as it refuses `argv`, the log included."""
    caplog.set_level(logging.DEBUG)
    try:
        status = cli.main(argv)
    except SystemExit as exited:
        status = exited.code
    printed = capsys.readouterr()
    assert status in (1, 2)
    return f'{printed.out}{printed.err}{caplog.text}'


@pytest.mark.parametrize('joined', [False, True], ids=['a-word-of-its-own', 'behind-an-equals-sign'])
@pytest.mark.parametrize('whole', [False, True], ids=['shortened', 'whole'])
@pytest.mark.parametrize('option', file_options(), ids=lambda option: ' '.join([*option.argv, option.flag]))
def test_a_secret_given_to_a_file_option_is_not_repeated(
    option: FileOption,
    whole: bool,
    joined: bool,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    flag = option.flag if whole else option.flag.removesuffix(SUFFIX)

    said = _refused([*option.argv, *([f'{flag}={SECRET}'] if joined else [flag, SECRET])], capsys, caplog)

    assert SECRET not in said
    assert 'Traceback' not in said
    # By the name it was given under: a shortened one is refused itself, and
    # not taken for the option it begins.
    assert flag in said.splitlines()[-1].split()


RUNNERS = 'runner-registration'
DISPATCH_KEY = 'github-dispatch-key'


@pytest.mark.parametrize(
    'argv',
    [
        pytest.param(['derived', RUNNERS, '--token', SECRET, 'record'], id='where-a-verb-belongs'),
        pytest.param(['--token', SECRET, 'derived', RUNNERS, 'record'], id='where-a-subject-belongs'),
        pytest.param(['derived', DISPATCH_KEY, 'record', f'--from-kit={SECRET}'], id='to-an-option-that-takes-none'),
        pytest.param(['derived', DISPATCH_KEY, 'recover', '--generation', SECRET], id='where-a-number-belongs'),
        pytest.param(['derived', RUNNERS, 'record', SECRET], id='to-no-option'),
        pytest.param(
            ['derived', RUNNERS, 'record', f'-----BEGIN KEY-----\n{SECRET}'], id='a-key-that-reads-as-an-option'
        ),
    ],
)
def test_a_secret_that_the_parser_refuses_is_not_repeated(
    argv: list[str], capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    said = _refused(argv, capsys, caplog)

    assert SECRET not in said
    assert 'BEGIN' not in said


def test_an_option_misspelled_ahead_of_a_subject_is_pointed_at(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    said = _refused(['--kdb', 'kit.kdbx', 'kit', 'ls'], capsys, caplog)

    # The parser read the option's value as the subject. `kit` was typed and
    # is declared, so the declared subjects alone would contradict the reader.
    assert "(choose from 'root', 'seed', 'kit', 'derived'); an option ahead of it" in said


@pytest.mark.parametrize(
    'sentence',
    [
        f'Unrecognized arguments: {SECRET}',
        f"argument <verb>: invalid choice: {SECRET} (choose from 'record')",
        f"argument <verb>: invalid choice: '{SECRET}'",
    ],
    ids=['unknown', 'the-typed-word-unquoted', 'no-declared-values'],
)
def test_a_sentence_worded_as_another_python_may_have_it_is_withheld(
    sentence: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        command_line.CommandParser(prog='credentials').error(sentence)

    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize('path', ['not-text', '~no-such-user'])
def test_a_path_that_leads_to_no_text_is_refused_in_one_line(
    path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.chdir(tmp_path)
    _ = Path('not-text').write_bytes(b'\xff\xfe')

    assert cli.main(['derived', RUNNERS, 'record', '--token-file', path]) == 1

    assert len(caplog.records[-1].getMessage().splitlines()) == 1
    assert caplog.records[-1].exc_info is None
