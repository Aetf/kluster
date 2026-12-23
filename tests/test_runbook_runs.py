"""Every run a runbook gives of a stack CI deploys goes through `ci-stack` (docs/framework/pulumi.md §3.4).

What is read is every tracked markdown document outside the generated
`sdks/` and `docs/rfc/`, whose bodies keep the words they were decided in
(docs/framework/rfc.md §5.3) and give nothing to run today. In a document:

-   **the code blocks** (`blocks`), indented and fenced, a fence labeled
    with another language than the shell's left out. A block that is no
    shell says so by such a label, `text` among them;
-   **the inline code spans that hold a `mise` command**, which is how a step
    gives a command to run as written. A span in the tool's own spelling,
    `pulumi preview --stack dns`, names a run, one already made among them,
    and gives nothing to run (docs/style/README.md, "Comments and docs").

A command there is refused (`direct_runs`) where it runs `pulumi` against a
stack CI deploys: by its name, by the binary `mise which` names, or through a
function of the document that hands its arguments on to it. After `--stack`
or `-s`, a stack the words leave open, a placeholder or a variable, is
refused as well, and so is `<stack>` anywhere. So is a shell function named
for such a stack, where it is defined and where it is called. A stack is one
CI deploys by `ci_stack.stacks()`. What names another stack is not this
rule's: an operator stack, or a stack of another repository's checkout or of
a scratch project.
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import NamedTuple

import fences
import process_sessions
import pytest

from kluster.scripts import ci_stack, prose

ROOT = Path(__file__).parent.parent

#: The documents that still give a run outside `ci-stack`, each with why. One
#: that gives none is refused here, so an entry goes with its last such run.
NOT_YET_MOVED = {
    'docs/framework/ci.md': "§3.2's drift repair and §3.3's hung-apply procedure, which a later change moves; "
    'its diagram of the workflows reads as calls of `dns` and its like until its fence is labeled `text`',
}

#: The info strings of a fence that may hold shell, no label among them.
SHELL = {'', 'sh', 'bash', 'zsh', 'shell', 'console'}

#: A list item's marker, and the blanks up to its content.
ITEM = re.compile(r'(?:[-*+]|\d+[.)])(?: +|$)')

#: An inline code span: the text between two equal runs of backticks, within one paragraph.
SPAN = re.compile(r'(?<!`)(`+)(?!`)((?:(?!\n[ \t]*\n).)+?)(?<!`)\1(?!`)', re.DOTALL)

HEREDOC = re.compile(r'<<(-?)[ \t]*([\'"]?)(\w+)\2')

#: What a reader fills in, `<the scratch network's id>`, whose apostrophe opens no quote.
PLACEHOLDER = re.compile(r'<[A-Za-z][^<>|;&\n]*>')

#: The words that may stand ahead of a command's name in the shell's grammar.
RESERVED = {'{', '!', 'if', 'then', 'elif', 'else', 'while', 'until', 'do', 'time', 'function'}


class Step(NamedTuple):
    """Something a document gives to run, and the line it opens on."""

    line: int
    text: str


def blocks(text: str) -> tuple[list[Step], str]:
    """The code blocks of a document that may hold shell, and its prose, with every block blank there.

    An indented block is CommonMark's: after a blank line, a line indented four
    columns or more past the content of the list item it stands in, and
    every line after it that is as deep or blank. A fence may hold shell where
    its label is one of `SHELL`.
    """
    found: dict[int, list[str]] = {}
    for line, fence in fences.lines(text):
        if fence is not None and fence.info in SHELL:
            found.setdefault(fence.opened_at + 1, []).append(line)
    outside: list[str] = []
    #: The column each open list item's content starts at, the innermost last.
    items: list[int] = []
    #: The first line of the indented block being read, and 0 outside one.
    indented = 0
    after_blank = True
    for number, line in enumerate(fences.prose(text).splitlines(), start=1):
        blank = not line.strip()
        indent = len(line) - len(line.lstrip())
        base = next((column for column in reversed(items) if column <= indent), 0)
        if not blank and (indented or after_blank) and indent >= base + 4:
            indented = indented or number
            found.setdefault(indented, []).append(line)
            outside.append('')
        else:
            if not blank:
                indented = 0
                item = ITEM.match(line.lstrip())
                if after_blank or item:
                    items = [column for column in items if column <= indent]
                if item:
                    items.append(indent + item.end())
            outside.append(line)
        after_blank = blank
    return [Step(at, textwrap.dedent('\n'.join(block))) for at, block in sorted(found.items())], '\n'.join(outside)


def commands(script: str) -> list[list[str]]:
    """The commands of a shell script, each its words with their quotes taken off.

    A command ends where the shell ends one, at a line's end, a `;`, a `|` or
    an `&`, and what a substitution or a subshell runs is a command of its
    own, read out of double quotes as well. A comment and a here-document's
    text are left out. A redirection stays among the words, and so does a
    word the shell expands, as it is written.
    """
    found: list[list[str]] = []
    _ = _scan(script, 0, '', found)
    return found


def _scan(text: str, at: int, closer: str, found: list[list[str]]) -> int:
    """Read commands from `at` into `found`, up to an unquoted `closer`; the offset past it."""
    words: list[str] = []
    word: str | None = None
    heredocs: list[tuple[str, bool]] = []

    def end_word() -> None:
        nonlocal word
        if word is not None:
            words.append(word)
        word = None

    def end_command() -> None:
        end_word()
        if words:
            found.append(words.copy())
        words.clear()

    while at < len(text):
        char = text[at]
        if closer and char == closer:
            end_command()
            return at + 1
        if text.startswith('\\\n', at):
            at += 2
        elif char == '\\':
            word = (word or '') + text[at + 1 : at + 2]
            at += 2
        elif char == "'":
            end = text.find("'", at + 1)
            if end < 0:
                raise ValueError(f'a quote that never closes: {text[at : at + 80]!r}')
            word = (word or '') + text[at + 1 : end]
            at = end + 1
        elif char == '"':
            quoted, at = _double_quoted(text, at + 1, found)
            word = (word or '') + quoted
        elif text.startswith('$(', at):
            at, value = _substituted(text, at + 2, ')', found)
            word = (word or '') + value
        elif char == '`':
            at, value = _substituted(text, at + 1, '`', found)
            word = (word or '') + value
        elif char == '#' and word is None:
            at = _end_of_line(text, at)
        elif text.startswith('()', at):
            word = (word or '') + '()'
            at += 2
        elif char == '(':
            at = _scan(text, at + 1, ')', found)
        elif opened := None if text.startswith('<<<', at) else HEREDOC.match(text, at):
            heredocs.append((opened[3], bool(opened[1])))
            at = opened.end()
        elif placeholder := PLACEHOLDER.match(text, at):
            word = (word or '') + placeholder[0]
            at = placeholder.end()
        elif char == '\n':
            end_command()
            at += 1
            for delimiter, tabbed in heredocs:
                at = _past_heredoc(text, at, delimiter, tabbed)
            heredocs.clear()
        elif char in ' \t':
            end_word()
            at += 1
        elif char in ';|)' or (char == '&' and text[at - 1 : at] not in ('<', '>')):
            end_command()
            at += 1
        else:
            word = (word or '') + char
            at += 1
    if closer:
        raise ValueError(f'a {closer!r} that never comes: {text[-80:]!r}')
    end_command()
    return at


def _substituted(text: str, at: int, closer: str, found: list[list[str]]) -> tuple[int, str]:
    """Read a substitution that opened ahead of `at`: the offset past it, and what it stands for in its word.

    That is `pulumi` for `$(mise which pulumi)`, which prints the path of the
    binary, and `$()` for any other, whose output the words do not say.
    """
    inside: list[list[str]] = []
    at = _scan(text, at, closer, inside)
    found += inside
    return at, 'pulumi' if [command[-2:] for command in inside] == [['which', 'pulumi']] else '$()'


def _double_quoted(text: str, at: int, found: list[list[str]]) -> tuple[str, int]:
    """The text of a double-quoted string that opened ahead of `at`, and the offset past its end."""
    quoted = ''
    while at < len(text) and text[at] != '"':
        if text.startswith('$(', at):
            at, value = _substituted(text, at + 2, ')', found)
            quoted += value
        elif text[at] == '\\':
            quoted += text[at + 1 : at + 2]
            at += 2
        else:
            quoted += text[at]
            at += 1
    if at >= len(text):
        raise ValueError(f'a double quote that never closes: {text[-80:]!r}')
    return quoted, at + 1


def _end_of_line(text: str, at: int) -> int:
    end = text.find('\n', at)
    return len(text) if end < 0 else end


def _past_heredoc(text: str, at: int, delimiter: str, tabbed: bool) -> int:
    while at < len(text):
        end = _end_of_line(text, at)
        line = text[at:end]
        at = end + 1
        if (line.lstrip('\t') if tabbed else line) == delimiter:
            return at
    raise ValueError(f'a here-document that never ends: {delimiter}')


def direct_runs(given: Sequence[Step]) -> list[str]:
    """The commands of one document's steps that run a stack CI deploys other than through `ci-stack`.

    The steps are read as one, since a runbook defines a function in one
    block and calls it in a later one. A step that says nothing the rule turns
    on is not read as shell, so a listing with a stray quote in it fails
    nothing. One that does and cannot be read is a `ValueError` that opens
    with its line.
    """
    stacks = set(ci_stack.stacks())
    turns_on = re.compile(rf'pulumi|--stack|-[A-Za-z]*s\b|<stack>|{"|".join(map(re.escape, sorted(stacks)))}')
    every: list[list[str]] = []
    for line, text in given:
        if turns_on.search(text):
            try:
                every += commands(text)
            except ValueError as exc:
                raise ValueError(
                    f'{line}: {exc}. Close it, or, where the block is no shell, put it in a fence labeled with its '
                    'language, `text` for a listing'
                ) from exc
    every = _with_pulumi_named(every)
    wrappers = _wrappers(every)
    return [
        ' '.join(command)
        for command in every
        if stacks & set(_heads(command))
        or (_starts_pulumi(command, wrappers) and any(_may_be(word, stacks) for word in _named(command)))
    ]


def _with_pulumi_named(every: Sequence[Sequence[str]]) -> list[list[str]]:
    """The commands with each variable the document sets to `pulumi`'s path read as `pulumi`."""
    assigned = [re.fullmatch(r'(\w+)=(?:.*/)?pulumi', word) for command in every for word in command]
    names = {spelled for match in assigned if match for spelled in (f'${match[1]}', f'${{{match[1]}}}')}
    return [['pulumi' if word in names else word for word in command] for command in every]


def _heads(command: Sequence[str]) -> list[str]:
    """The function a command opens the definition of, if any, and then the name of what it runs."""
    heads: list[str] = []
    for word in command:
        if word.endswith('()'):
            heads.append(word.removesuffix('()'))
        elif word not in RESERVED:
            return [*heads, word]
    return heads


def _wrappers(every: Sequence[Sequence[str]]) -> set[str]:
    """The functions whose body hands their arguments on to `pulumi`."""
    found: set[str] = set()
    defining = ''
    for command in every:
        if command[0].endswith('()'):
            defining = command[0].removesuffix('()')
        elif command[0] == '}':
            defining = ''
        if defining and _starts_pulumi(command, set()) and {'$@', '$*'} & set(command):
            found.add(defining)
    return found


def _starts_pulumi(command: Sequence[str], wrappers: set[str]) -> bool:
    """Whether a command runs `pulumi`, whatever stands ahead of it, but for the operator stacks' own driver."""
    if 'operator-stack' in command:
        return False
    return bool(wrappers & set(_heads(command)[-1:])) or any(word.rsplit('/', 1)[-1] == 'pulumi' for word in command)


def _named(command: Sequence[str]) -> Iterator[str]:
    """Each word that may name a stack: any word whole, a flag's or a variable's value, and `-s`'s written to it.

    A stack is named by position as well as by `--stack`: `stack init dns`.
    What follows `--stack` or `-s` is marked with a leading `=`, since there a
    word that is not a literal is a stack the command leaves open.
    """
    for word, following in zip(command, [*command[1:], ''], strict=True):
        if word == '--stack' or re.fullmatch(r'-[A-Za-z]*s', word):
            yield f'={following}'
        elif word.startswith('--stack='):
            yield word.removeprefix('--stack')
        elif shorthand := re.fullmatch(r'-s=?(.+)', word):
            yield f'={shorthand[1]}'
        else:
            yield word.rsplit('=', 1)[-1]


def _may_be(word: str, stacks: set[str]) -> bool:
    """Whether a word is a stack CI deploys, qualified or not, or leaves open which stack a flag names."""
    opened = word.startswith('=') and re.search(r'[$<]', word) is not None
    return opened or word == '<stack>' or word.removeprefix('=').rsplit('/', 1)[-1] in stacks


def steps(text: str) -> list[Step]:
    """What a document gives to run: its code blocks, and each inline span that holds a `mise` command."""
    found, outside = blocks(text)
    for span in SPAN.finditer(outside):
        inline = ' '.join(span[2].split())
        if re.search(r'\bmise ', inline):
            found.append(Step(outside.count('\n', 0, span.start()) + 1, inline))
    return found


def documents() -> list[str]:
    """Every markdown document the prose gate reads, but the RFCs."""
    listed = process_sessions.run(
        ['git', 'ls-files', '-z', '--', *prose.MARKDOWN, ':(exclude)docs/rfc/'], cwd=ROOT, text=True, timeout=60
    )
    return [path for path in listed.stdout.split('\0') if path]


def refused_in(path: str) -> list[str]:
    """The direct runs of the document at `path`; a `ValueError` naming the path where a step cannot be read."""
    try:
        return direct_runs(steps((ROOT / path).read_text()))
    except ValueError as exc:
        raise ValueError(f'{path}:{exc}') from exc


def test_every_runbook_runs_a_stack_ci_deploys_through_ci_stack() -> None:
    read_here = documents()
    assert {'README.md', 'docs/operations.md', *NOT_YET_MOVED} <= set(read_here), read_here

    assert {path: runs for path in read_here if path not in NOT_YET_MOVED and (runs := refused_in(path))} == {}


def test_a_document_is_excepted_only_while_it_gives_a_direct_run() -> None:
    assert [path for path in NOT_YET_MOVED if not refused_in(path)] == []


#: Documents that give a stack CI deploys a run of its own path, one per way a
#: runbook can write one.
DIRECT = [
    pytest.param('```sh\nmise x -- pulumi up --stack dns\n```\n', id='a bare run'),
    pytest.param('```sh\npulumi preview -s apps --diff\n```\n', id='the shorthand'),
    pytest.param('```sh\nmise x -- pulumi preview --stack=organization/kluster-py/dns\n```\n', id='a qualified name'),
    pytest.param('```sh\nmise x -- pulumi preview --stack <stack>\n```\n', id='a placeholder'),
    pytest.param('```sh\nmise x -- pulumi stack init k8s-base --no-select\n```\n', id='a stack named by position'),
    pytest.param('```sh\nmise x -- env PULUMI_STACK=apps pulumi up\n```\n', id='a stack named by a variable'),
    pytest.param(
        '```sh\nmise x -- env -u PULUMI_CONFIG_PASSPHRASE PULUMI_CONFIG_PASSPHRASE_FILE=f \\\n'
        '    pulumi preview --stack physical\n```\n',
        id='an inline environment, continued',
    ),
    pytest.param(
        '```sh\nstate() {\n    (cd "$CHECKOUT" && mise x -- pulumi "$@" --stack physical)\n}\n```\n',
        id='a function that names the stack',
    ),
    pytest.param('```sh\nphysical() { ./run "$@"; }\n```\n', id='a function named for the stack'),
    pytest.param('With `physical` as elsewhere:\n\n    physical up\n', id='a call of a function defined elsewhere'),
    pytest.param(
        '```sh\npq() { mise x -- pulumi "$@"; }\n```\n\nThen:\n\n```sh\npq stack export --stack dns | jq .\n```\n',
        id='a function given the stack in a later block',
    ),
    pytest.param(
        '```sh\nfor s in dns apps; do\n  mise x -- pulumi preview --stack "$s"\ndone\n```\n', id='a loop over stacks'
    ),
    pytest.param('```sh\nxargs mise x -- pulumi state unprotect --stack dns --yes < urns\n```\n', id='an xargs'),
    pytest.param(
        '```sh\nAP="$(mise x -- pulumi config get "$KEY" --stack dns)"; echo "$AP"\n```\n',
        id='a substitution inside double quotes',
    ),
    pytest.param(
        '```sh\nmise x -- pulumi refresh --target "$(urn \'a|b\')" --stack dns\n```\n',
        id='a stack after a substitution',
    ),
    pytest.param(
        "```sh\ncat > f <<'EOF'\nit's a file\nEOF\nmise x -- pulumi up --stack dns\n```\n", id='after a here-document'
    ),
    pytest.param(
        '-   A step:\n\n    1.  And its own:\n\n            mise x -- pulumi up --stack dns\n', id='an indented block'
    ),
    pytest.param('```\nmise x -- pulumi up --stack dns\n```\n', id='a fence with no label'),
    pytest.param('Put it back with `mise x -- pulumi up\n--refresh --stack dns`.\n', id='an inline step'),
    pytest.param('Run `timeout 600 mise x -- pulumi up --stack dns`.\n', id='an inline step under a wrapper'),
    pytest.param(
        '`(umask 077; mise x -- pulumi stack output kubeconfig --show-secrets --stack physical > "$KC")`\n',
        id='an inline step in a subshell',
    ),
    pytest.param(
        '```sh\nPULUMI=$(mise which pulumi)\n'
        'phys() { env -u PULUMI_CONFIG_PASSPHRASE PULUMI_CONFIG_PASSPHRASE_FILE=f "$PULUMI" "$@" --stack physical; }\n'
        'phys up\n```\n',
        id='a function over the binary in a variable',
    ),
    pytest.param('```sh\n"$(mise which pulumi)" up --stack dns\n```\n', id='the binary mise names'),
    pytest.param(
        '```sh\nsed -n p <urns | xargs mise x -- pulumi state unprotect --stack dns --yes >/dev/null\n```\n',
        id='between two redirections',
    ),
    pytest.param('```sh\npulumi up -s=dns\n```\n', id='the shorthand with an equals sign'),
]


@pytest.mark.parametrize('document', DIRECT)
def test_a_direct_run_is_refused(document: str) -> None:
    assert direct_runs(steps(document))


#: Documents that give no such run.
ADMITTED = [
    pytest.param(
        '```sh\nurn() { mise x uv -- uv run ci-stack dns stack --show-urns | grep "$1"; }\n'
        'mise x uv -- uv run ci-stack dns refresh --target "$(urn a)"\n```\n',
        id='through ci-stack',
    ),
    pytest.param('```sh\nmise x uv -- uv run operator-stack <stack> pulumi stack export\n```\n', id='the driver'),
    pytest.param('```sh\nmise x -- pulumi preview --stack github\n```\n', id='an operator stack'),
    pytest.param('```sh\n(cd ~/legacy && mise x -- pulumi stack history --stack dev)\n```\n', id='a legacy stack'),
    pytest.param('```sh\nmise x -- pulumi stack ls --all\n```\n', id='a run that names no stack'),
    pytest.param('```sh\n# pulumi up --stack dns\n```\n', id='a comment'),
    pytest.param('```sh\nmise x -- gh secret list --env physical\n```\n', id="another tool's argument"),
    pytest.param('On that day `pulumi preview --stack dns` exited 0.\n', id='a run named in prose'),
    pytest.param(
        '```sh\nPULUMI=$(mise which pulumi)\nprobe() { (cd "$PROBE" && "$PULUMI" "$@"); }\n'
        'probe stack init probe\n```\n',
        id='a scratch probe',
    ),
    pytest.param("As it prints:\n\n    the row's key\n", id='a listing that is no shell and names no stack'),
    pytest.param('```python\nrun("pulumi up --stack dns")\n```\n', id='a block of another language'),
]


@pytest.mark.parametrize('document', ADMITTED)
def test_what_is_no_direct_run_is_admitted(document: str) -> None:
    assert direct_runs(steps(document)) == []


def test_a_block_that_cannot_be_read_is_named_by_its_file_and_line(tmp_path: Path) -> None:
    document = tmp_path / 'runbook.md'
    _ = document.write_text("```sh\ntrue\n```\n\nAs it prints:\n\n    pulumi's lock on dns\n")

    with pytest.raises(ValueError, match=re.escape(f'{document}:7: ')):
        _ = refused_in(str(document))
