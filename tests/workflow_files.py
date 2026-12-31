"""The workflow files and composite actions under `.github/`, read as the suites read them.

`test_conventions` holds the forge census to the literals these files spell,
`test_workflow_shape` holds every job to the shape framework/ci.md §3 asks of
it, and `test_gate_command` holds every test run they execute to the gate's
form. Each finds the files through `workflows_and_actions`, so they agree on
which files exist; the census and the shape test also read them through the
rest of the loaders here, so those agree on how a failure names a file and
what a job is. The suites that hold another pin of mise to CI's read CI's
through `mise_action_versions`, so they agree on which steps install it.
Both read a workflow's events through `workflow_triggers`, so they agree on
which workflows run for a pull request and which on `main`.

A job's or a step's `if:` is read through `Condition`, the one model here of
how GitHub evaluates one, so every case that reads a condition reads it the
same way.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import yaml

GITHUB = Path(__file__).parent.parent / '.github'


def workflows_and_actions() -> list[Path]:
    """The workflow files and the composite actions at `.github/actions/*/`.

    A step inside a composite action carries an `if:` and a `run:` GitHub
    evaluates exactly as it does a step written in the workflow, so a login or
    a label compared there is one the workflow branches on, and a census that
    read the workflows alone would be blind to it. Workflows can live nowhere
    but `.github/workflows/`, so that half of the set is closed by GitHub. A
    local action can live in any directory of the repository, and an action's
    step can `uses:` another, so that half is closed by a case instead: every
    local `uses:` in a file here resolves to a file here
    (`test_conventions.test_every_local_action_a_step_uses_is_one_the_censuses_read`),
    which is what makes reading this set the same as reading every step a
    workflow runs out of this repository.

    Both spellings of the suffix, because GitHub reads `.yml` and `.yaml`
    identically, and a file named the other way would be invisible the same way.
    """
    return sorted(
        path
        for pattern in ('workflows/*.yml', 'workflows/*.yaml', 'actions/*/action.yml', 'actions/*/action.yaml')
        for path in GITHUB.glob(pattern)
    )


def github_name(path: Path) -> str:
    """How a failure names a file: relative to `.github/`, since every action file is `action.yml`."""
    return str(path.relative_to(GITHUB))


def mapping(value: object, what: str) -> dict[str, object]:
    """`value` as a mapping, or a failure naming `what` was not one."""
    assert isinstance(value, dict), f'{what} is not a mapping'
    return cast('dict[str, object]', value)


def read_workflow(path: Path) -> dict[str, object]:
    """A workflow or action file, parsed."""
    return mapping(yaml.safe_load(path.read_text()), github_name(path))


def workflow_on(workflow: dict[str, object]) -> object:
    """A workflow's `on:` block, under the key PyYAML reads it as.

    YAML 1.1 reads a bare `on` key as the boolean `true`, which is how PyYAML
    hands it back, so a read under the string alone finds no trigger in any
    workflow here.
    """
    keyed = cast('dict[object, object]', workflow)
    return keyed.get('on', keyed.get(True))


def workflow_triggers(workflow: dict[str, object]) -> set[str]:
    """The events a workflow runs on, in any of the three shapes `on:` takes."""
    on = workflow_on(workflow)
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return {str(event) for event in cast('list[object]', on)}
    return {str(event) for event in mapping(on, 'on:')}


def workflow_jobs(workflow: dict[str, object], what: str) -> dict[str, dict[str, object]]:
    """A workflow's jobs by name; `what` names the workflow in a failure."""
    jobs = mapping(workflow.get('jobs'), f'{what} jobs:')
    return {name: mapping(job, f'{what} job {name}') for name, job in jobs.items()}


def mise_action_versions() -> dict[str, object]:
    """The `version` input of every `jdx/mise-action` step, by file, job and step position."""
    versions: dict[str, object] = {}
    for path in workflows_and_actions():
        document = read_workflow(path)
        if path.parent.name == 'workflows':
            jobs = mapping(document.get('jobs'), f'{github_name(path)} jobs:')
            groups = {name: mapping(job, f'{github_name(path)} job {name}').get('steps') for name, job in jobs.items()}
        else:
            groups = {'runs': mapping(document.get('runs'), f'{github_name(path)} runs:').get('steps')}
        for name, steps in groups.items():
            for index, step in enumerate(cast('list[object]', steps or [])):
                step_map = mapping(step, f'{github_name(path)} {name} step {index}')
                uses = step_map.get('uses')
                if isinstance(uses, str) and uses.startswith('jdx/mise-action@'):
                    inputs = mapping(step_map.get('with', {}), f'{github_name(path)} {name} step {index} with:')
                    versions[f'{github_name(path)} {name} step {index}'] = inputs.get('version')
    return versions


#: A token of a condition, by kind: a string or a number literal, an operator
#: or punctuation, a name. Anything else stops the read, so a condition in a form
#: `Condition` does not model fails rather than reading as something it is not.
CONDITION_TOKEN = re.compile(
    r"\s*(?:(?P<string>'[^']*')|(?P<number>\d+)|(?P<operator>==|!=|&&|\|\||[().!])|(?P<name>[A-Za-z_][\w-]*))"
)
#: The nodes a condition reads that evaluate to a boolean.
BOOLEAN_NODES = frozenset({'==', '!=', '&&', '||', '!', 'always'})

#: A read condition: an operator or kind, then its operands.
type _Node = tuple[object, ...]


class Condition:
    """A job's or a step's `if:`, read as GitHub evaluates it.

    The model covers what the conditions read here are written in: `==` and
    `!=` between a property path (`github.ref`, `needs.<job>.result`,
    `steps.<id>.outputs.<name>`) and a string literal, which ignore case as
    GitHub's do; the same between a path and a whole number, for which GitHub
    makes a number of the path's string, as it is told to compare two types
    (`github.run_attempt` is a string; "Operators" and "`github` context" in
    GitHub's reference of expressions and of contexts); `&&` and `||` between
    such comparisons, one of the two at each level of parentheses;
    parentheses; `!` before a pair of them; and `always()`. A condition naming
    no status function is evaluated as `success() && (<condition>)`, as GitHub
    does, and an empty one as `success()` alone. Anything else -- another function, operator or
    literal, a bare name, a comparison of two paths or two literals, a path
    read for its truth, `&&` beside `||` with no parentheses to say which
    binds first -- is refused while the condition is read.

    A path's value is a string the caller gives, and a path the condition
    reads that is given no value is refused rather than read as GitHub's
    empty value, so a caller that gives exactly the paths a condition may
    read has one that reads anything else fail by name.
    """

    def __init__(self, text: str, where: str) -> None:
        self.where = where
        self.tokens = self._tokenize(text.strip())
        self.position = 0
        self.always = False
        #: Every comparison the condition makes, as the path and the literal it compares.
        self.comparisons: set[tuple[str, str]] = set()
        self.tree: _Node | None = self._boolean(self._logical()) if self.tokens else None
        assert self.position == len(self.tokens), f'{where}: {text!r} has text past its end'

    @property
    def paths(self) -> set[str]:
        """Every property path the condition reads."""
        return {path for path, _ in self.comparisons}

    def runs(self, values: Mapping[str, str], succeeded: bool) -> bool:
        """Whether the job or step runs, each path holding its value in `values` and `success()` answering `succeeded`.

        `success()` is GitHub's: at a job, every job up its chain succeeded --
        the jobs it needs and every job they depend on in turn, so a job
        skipped or failed anywhere above stops it, which is how a skip
        cascades down a chain; at a step, every step before it in its job.
        """
        missing = sorted(self.paths - values.keys())
        assert not missing, f'{self.where}: reads {missing}, which have no value here'
        value = True if self.tree is None else self._evaluate(self.tree, values)
        return value if self.always else succeeded and value

    def _tokenize(self, text: str) -> list[tuple[str, str]]:
        tokens: list[tuple[str, str]] = []
        position = 0
        while text[position:].strip():
            found = CONDITION_TOKEN.match(text, position)
            assert found and found.lastgroup, f'{self.where}: {text[position:]!r} is not read here'
            tokens.append((found.lastgroup, found.group(found.lastgroup)))
            position = found.end()
        return tokens

    def _peek(self) -> tuple[str, str] | None:
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def _take(self, expected: tuple[str, str] | None = None) -> tuple[str, str]:
        token = self._peek()
        assert token is not None, f'{self.where}: the condition ends early'
        assert expected is None or token == expected, f'{self.where}: expected {expected}, not {token}'
        self.position += 1
        return token

    def _boolean(self, node: _Node) -> _Node:
        assert node[0] in BOOLEAN_NODES, f'{self.where}: {node!r} is read for its truth, which is not modeled here'
        return node

    def _logical(self) -> _Node:
        node = self._comparison()
        operator: str | None = None
        while (token := self._peek()) in {('operator', '&&'), ('operator', '||')}:
            assert operator in {None, token[1]}, f'{self.where}: && beside || with no parentheses around either'
            operator = token[1]
            self._take()
            node = (operator, self._boolean(node), self._boolean(self._comparison()))
        return node

    def _comparison(self) -> _Node:
        node = self._primary()
        while (token := self._peek()) in {('operator', '=='), ('operator', '!=')}:
            self._take()
            other = self._primary()
            sides = {node[0]: node, other[0]: other}
            assert sides.keys() == {'path', 'literal'}, f'{self.where}: {token[1]} between {node!r} and {other!r}'
            path, literal = str(sides['path'][1]), sides['literal'][1]
            self.comparisons.add((path, str(literal)))
            node = (token[1], path, literal)
        return node

    def _primary(self) -> _Node:
        kind, text = self._take()
        if (kind, text) == ('operator', '('):
            node = self._logical()
            self._take(('operator', ')'))
            return node
        if (kind, text) == ('operator', '!'):
            return ('!', self._boolean(self._primary()))
        if kind == 'number':
            return ('literal', int(text))
        if kind == 'string':
            return ('literal', text[1:-1])
        assert kind == 'name', f'{self.where}: {text!r} cannot start an operand'
        if text == 'always':
            self._take(('operator', '('))
            self._take(('operator', ')'))
            self.always = True
            return ('always',)
        path = [text]
        while self._peek() == ('operator', '.'):
            self._take()
            kind, segment = self._take()
            assert kind == 'name', f'{self.where}: {segment!r} is no property name'
            path.append(segment)
        assert len(path) > 1, f'{self.where}: {text!r} is not modeled here'
        return ('path', '.'.join(path))

    def _evaluate(self, node: _Node, values: Mapping[str, str]) -> bool:
        match node:
            case ('always',):
                return True
            case ('!', negated):
                return not self._evaluate(cast('_Node', negated), values)
            case (('==' | '!=') as operator, str() as path, int() as number):
                return (values[path] == str(number)) == (operator == '==')
            case (('==' | '!=') as operator, str() as path, str() as literal):
                return (values[path].casefold() == literal.casefold()) == (operator == '==')
            case (('&&' | '||') as operator, left, right):
                lhs = self._evaluate(cast('_Node', left), values)
                rhs = self._evaluate(cast('_Node', right), values)
                return (lhs and rhs) if operator == '&&' else (lhs or rhs)
            case _:
                raise AssertionError(f'{self.where}: unread node {node!r}')
