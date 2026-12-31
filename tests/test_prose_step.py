"""The prose gate's one run of the checker reads what it is given, reports it, and ends.

`prose` hands every file to one run of `ltex-cli-plus` under the
configuration `ltex-config` writes, and reads the findings off what it prints
(framework/ci.md §3). One start of the pinned checker, over four documents,
answers for each claim of this module, and each claim fails by its own name:

- The checker reads both word lists. It drops a reference to a list file in
  silence, so a configuration that lost either would read as a run with
  nothing to say about it (AGENTS.md, "Writing the prose"). Two copies of a
  document hold one word only the dictionary admits and one finding only a
  disabled rule raises. The copy checked as `en-US`, the language both lists
  are keyed by, reports nothing. The one that opens with the checker's magic
  comment for `en-GB`, which no list is keyed by, reports both, which shows
  that the document raises them at all.
- Each finding is annotated with its file and line, one whose rule has a
  hyphen in its name included.
- A finding fails the step.
- Neither document the checker can hang on hangs it (`ltex_checker`). What
  names the document a run hangs on is what `prose` leaves in the log for a
  reader of a hung step: the last file the checker says it comes to.

That the checker needs both workarounds is `tests/test_ltex_stack.py`.
"""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
from pathlib import Path

import ltex_checker
import process_sessions
import pytest

from kluster.scripts import ltex_config

ROOT = Path(__file__).parent.parent

#: A word no dictionary but this one holds, written with the capital the
#: entry has, since the dictionary is case-sensitive.
WORD = 'Frobnicatorix'
#: The rule the repeated word below raises.
REPEATED = 'ENGLISH_WORD_REPEAT_RULE'
#: The rule `en-GB` raises on a word outside its dictionary.
SPELLING = 'MORFOLOGIK_RULE_EN_GB'
DOCUMENT = f'# Notes\n\nThe {WORD} is is ready.\n'
#: The magic comment that has the checker read the rest of a file as `en-GB`.
EN_GB = '<!-- LTeX: language=en-GB -->\n\n'
#: A sentence, and the rule it raises.
HYPHENATED = ('\nThey asked my mother in low.\n', 'MOTHER-IN-LOW')

#: `ltex-cli-plus`'s exit when it reports a finding.
FINDINGS = 3

#: `prose`'s check of the files named after the configuration.
STEP = """
import sys
from pathlib import Path
from kluster.scripts import prose
sys.exit(prose.check(sys.argv[2:], Path(sys.argv[1])))
"""


def _rules(output: str, document: Path) -> list[str]:
    """The rule of each finding the checker reported on `document`, sorted."""
    return sorted(re.findall(rf'^{re.escape(str(document))}:\d+:\d+: \w+: .*\[(.+)\]$', output, re.M))


def _annotated(output: str, document: Path) -> list[str]:
    """The line of each annotation on `document`, in order."""
    return re.findall(rf'^::error file={re.escape(str(document))},line=(\d+),col=\d+::', output, re.M)


def test_one_run_of_the_checker_reads_every_file_and_reports_each_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, subtests: pytest.Subtests
) -> None:
    (tmp_path / '.vscode').mkdir()
    _ = ltex_config.word_list(tmp_path, 'dictionary').write_text(f'Homelab\n{WORD}\nhomelab\n')
    _ = ltex_config.word_list(tmp_path, 'disabledRules').write_text(f'GITHUB {REPEATED}\n')
    with monkeypatch.context() as inside:
        inside.chdir(tmp_path)
        assert ltex_config.main(['ltex.json']) == 0
    sentence, hyphenated = HYPHENATED
    texts = {
        'listed': DOCUMENT,
        'control': EN_GB + DOCUMENT + sentence,
        'lone-dollar': ltex_checker.LONE_DOLLAR,
        'logged': ltex_checker.LOGGED,
    }
    documents = {name: tmp_path / f'{name}.md' for name in texts}
    for name, document in documents.items():
        _ = document.write_text(texts[name])
    argv = [sys.executable, '-c', STEP, str(tmp_path / 'ltex.json'), *map(str, documents.values())]
    # Empty, the archive's launcher runs the JRE it bundles, which is the pinned one.
    environment = {**os.environ, 'JAVA_HOME': ''}

    exited = None
    with (
        (tmp_path / 'output').open('a') as log,
        contextlib.suppress(subprocess.TimeoutExpired),
        # From the checkout, whose `mise.toml` gives the checker its stack.
        process_sessions.started(argv, cwd=ROOT, env=environment, stdout=log, stderr=log) as step,
    ):
        exited = step.wait(timeout=ltex_checker.STOP_LOSS)
    output = (tmp_path / 'output').read_text()
    reached = re.findall(r"Checking '(.+)'\.\.\.$", output, re.M)
    hung_on = (reached or ['no file'])[-1] if exited is None else None

    with subtests.test('both word lists reach the checker'):
        assert _rules(output, documents['listed']) == [], output
        assert _rules(output, documents['control']) == sorted([SPELLING, REPEATED, hyphenated]), output
    with subtests.test('each finding is annotated with its file and line'):
        assert _annotated(output, documents['control']) == ['5', '5', '7'], output
    with subtests.test('a finding fails the step'):
        # A run that hung has no exit. On either document that can hang the
        # checker it fails by that document's claim below, and here otherwise.
        assert exited == FINDINGS or hung_on in (str(documents['lone-dollar']), str(documents['logged'])), output
    with subtests.test('the stack of mise.toml clears the overflow'):
        assert hung_on != str(documents['lone-dollar']), output
    with subtests.test('the configuration keeps the log of the server short'):
        assert hung_on != str(documents['logged']), output
