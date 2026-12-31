"""Every section reference in the repository's prose lands on a section that exists.

A **reference** is a `§N[.N…]` in a markdown document under `docs/`, in
`README.md` or in `AGENTS.md`, outside fenced code and inline code spans -- a
`§7.4` in backticks is a quotation, not a pointer. It is **named** when it
hangs off a document's name: `<file>.md §N.N`, `rfc-NNN §N.N`, a chain after
one name (`architecture.md §3.4 and §5.2`, `[rfc.md](…) §2`, `rfc-004 §11`),
`§N of <file>.md`, or a possessive (`its §8.4`, `that document's §2`) whose
antecedent is the nearest document named earlier in the paragraph. Everything
else is **bare**. A bare reference resolves against the document it appears
in, which is the only place a bare number is legible: a reader takes `§3.6`
as *this* document's §3.6, and so does a brief written from it. A named one
resolves against the document it names.

A range or a list (`§3.1–3.2`, `§§1, 4.4`) is read member by member, each
member landing on its own; a comma followed by a date is not a list.

A number **lands** on a numbered heading (`## 5.`, `### 5.3`), an inline
`**§5.3 …**` label (the runbooks number their steps that way), a numbered
list item under a heading that has no heading-numbered child -- no `### N.x`
heading and no `**§N.x**` label anywhere in the document -- (`§0.4` is item 4
of the list under §0, a form the documents and the code both use), and every
parent of one of those (§7 wherever §7.1 exists). Where §N has such a child,
`§N.M` is that child and nothing else, and the list under §N is cited in
words, "item M of §N": the rule is docs/style/README.md under "Comments and
docs", and this sweep is what holds it. The reading is
`kluster.scripts.dispatch.paths.sections`, which gives each number its lines
too, since an owned path may name a section by it (dispatch.md §1.1): the
runbooks of operations.md, which are labels, are held here to be sections of
their own lines, and two numbers of any document to share a line only where
one is a part of the other, which is how a claim tells their owners apart.

An accepted RFC's body is frozen: it keeps the words and the numbers the
decision was made in, and a cross-reference a later renumbering overtakes is
decoded in a dated note under the passage rather than edited in it
(framework/rfc.md §5.3). A **note** is the block quote that opens
`> **Updated:**`, to its last quoted line. So a document under `docs/rfc/`
whose status word is Accepted, Implemented or Superseded is checked in its
header -- the lines before the first `## ` heading -- and in its notes, and
the accepted text around the notes is not resolved at all. A note, or an
`Updated:` line of a header that has them, may restate a stale number the
accepted text carries. A Proposed one is live text throughout, and a status
word rfc.md §3.1 does not define is reported rather than read as either.
Resolving the accepted text at the acceptance commit instead would report the
same nothing, at the price of a test that reads history; what this form
leaves unreported is a body citation that was already dangling when the RFC
was accepted, and the pull request that accepted it was the place to catch
that.

The `Updated:` lines of the headers stand and gain none (framework/rfc.md
§2.1): a header's line dated after `LAST_HEADER_LINE`, or not dated, is
reported beside the references.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations, pairwise
from pathlib import Path

import pytest
from fences import prose

from kluster.scripts.dispatch.paths import OwnedPath, section_lines, sections

ROOT = Path(__file__).parent.parent

CODE_SPAN = re.compile(r'`[^`\n]*`')
NUMBER = r'\d+(?:\.\d+)*'
#: A range or a list continues a reference (`§3.1–3.2`, `§§1, 4.4`, `§4-5`);
#: a comma followed by a date does not (`§1, 2026-08-24`).
CONTINUATION = rf'(?:\s*[–-]\s*{NUMBER}|,\s*{NUMBER}(?!\d|\.\d|[–-]\d))'
REFERENCE = re.compile(rf'§({NUMBER})((?:{CONTINUATION})*)')
MEMBER = re.compile(NUMBER)
NAME = r'(?:[\w.-]+/)*[\w-]+\.md|rfc-\d{3}'
DOCUMENT = re.compile(rf'(?<![\w/])({NAME})\b', re.IGNORECASE)
FOLLOWING = re.compile(rf'^\s*(?:of|in)\s+({NAME})\b', re.IGNORECASE)
POSSESSIVE = re.compile(r"(?:\bits|\bwhose|\bthat document's)\s*$", re.IGNORECASE)
#: What may stand between a document's name and a `§` for the reference to
#: hang off that name: punctuation, another `§N`, a link's closing, a
#: connective, a step or item number, a possessive, or a short parenthetical.
CHAIN = re.compile(
    rf'^(?:[\s,;:/()+>`§—–-]|§{NUMBER}(?:{CONTINUATION})*|\]\([^)]*\)|\*\*'
    r'|\band\b|\bor\b|\bto\b|\bthrough\b|\bthen\b|\bstep\s*\d+|\bitem\s*\d+|\brule\s*\d+'
    r"|\bits\b|\bwhose\b|\bthat document's|\([^()]{0,80}\))*$"
)
#: How far back a name reaches: a chain longer than this is a paragraph, not a citation.
WINDOW = 140
STATUS = re.compile(r'^\*\s+\*\*Status:\*\*\s+(\w+)')
#: The status words rfc.md §3.1 defines. Every word but Proposed freezes the
#: body; a word outside the set is reported rather than read as either.
LIVE = {'Proposed'}
FROZEN = {'Accepted', 'Implemented', 'Superseded'}
HEADER_BULLET = re.compile(r'^\*\s+\*\*([^*]+):\*\*')
SECTION_HEADING = re.compile(r'^## ')
#: A header's `Updated:` line, with its date where it has one.
HEADER_LINE = re.compile(r'^\*\s+\*\*Updated:\*\*\s*(\d{4}-\d{2}-\d{2})?')
#: The date of the newest `Updated:` line that stands in a header. The list
#: gains none (rfc.md §2.1), so this date never moves forward.
LAST_HEADER_LINE = '2026-12-23'
#: The markers of a block quote, and the opening of one that is a note (rfc.md §5.3).
QUOTED = re.compile(r'^( *)>', re.MULTILINE)
NOTE = re.compile(r'^ *> \*\*Updated:\*\*')


@dataclass(frozen=True)
class Reference:
    """One `§` as a reader meets it: where it stands, what it says, and what it points at."""

    document: Path
    line: int
    section: str
    written: str
    name: str | None
    target: Path | None

    @property
    def text(self) -> str:
        """The reference as the reader sees it, and which member of a range or list it is."""
        member = f'§{self.section}' if self.written == f'§{self.section}' else f'§{self.section} in {self.written}'
        return f'{self.name} {member}' if self.name else member


class Corpus:
    """The documents the sweep reads, their prose, and what each one's numbers land on."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.documents = sorted(
            path.resolve()
            for path in (*root.glob('docs/**/*.md'), root / 'README.md', root / 'AGENTS.md')
            if path.is_file()
        )
        self.prose = {path: prose(path.read_text()) for path in self.documents}
        self.sections = {path: sections(text) for path, text in self.prose.items()}
        self.by_name: dict[str, list[Path]] = {}
        for path in self.documents:
            self.by_name.setdefault(path.name.lower(), []).append(path)
            if match := re.match(r'rfc-\d{3}', path.name, re.IGNORECASE):
                self.by_name.setdefault(match.group(0).lower(), []).append(path)

    def resolve(self, name: str, source: Path) -> Path | None:
        """The document a name means from `source`: by path, then by unique basename."""
        if '/' in name:
            for base in (source.parent, self.root / 'docs', self.root):
                candidate = (base / name).resolve()
                if candidate in self.sections:
                    return candidate
            name = name.rsplit('/', 1)[1]
        local = (source.parent / name).resolve()
        if local in self.sections:
            return local
        candidates = self.by_name.get(name.lower(), [])
        return candidates[0] if len(candidates) == 1 else None

    def references(self, document: Path) -> Iterator[Reference]:
        # A citation wraps inside a block quote as it does outside one, so the markers read as spaces.
        text = QUOTED.sub(r'\1 ', self.prose[document])
        spans = [(match.start(), match.end()) for match in CODE_SPAN.finditer(text)]
        starts = [start for start, _ in spans]
        for match in REFERENCE.finditer(text):
            # The one span that could hold it: the last to start ahead of it.
            ahead = bisect.bisect_left(starts, match.start())
            if ahead and match.start() < spans[ahead - 1][1]:
                continue
            before = text[max(0, match.start() - WINDOW) : match.start()]
            name = self._name_after(text[match.end() :]) or self._name_before(text, match.start(), before)
            for section in (match.group(1), *MEMBER.findall(match.group(2))):
                yield Reference(
                    document=document.relative_to(self.root),
                    line=text.count('\n', 0, match.start()) + 1,
                    section=section,
                    written=match.group(0),
                    name=name,
                    target=self.resolve(name, document) if name else document,
                )

    def _name_before(self, text: str, position: int, before: str) -> str | None:
        names = list(DOCUMENT.finditer(before))
        if names and CHAIN.match(before[names[-1].end() :]):
            return names[-1].group(1)
        if POSSESSIVE.search(before):
            paragraph = text[text.rfind('\n\n', 0, position) + 1 : position]
            if names := list(DOCUMENT.finditer(paragraph)):
                return names[-1].group(1)
        return None

    @staticmethod
    def _name_after(after: str) -> str | None:
        match = FOLLOWING.match(after)
        return match.group(1) if match else None

    def status(self, document: Path) -> tuple[int, str, int] | None:
        """An RFC's status word: its line, the word, and the line its body starts on."""
        if document.parent != (self.root / 'docs' / 'rfc').resolve():
            return None
        lines = self.prose[document].splitlines()
        first_section = next((index for index, line in enumerate(lines) if SECTION_HEADING.match(line)), len(lines))
        for index, line in enumerate(lines[:first_section]):
            if match := STATUS.match(line):
                return index + 1, match.group(1), first_section + 1
        return None

    def header_bullets(self, document: Path) -> list[str | None]:
        """Which header bullet each line belongs to, by its bold label; None outside one."""
        bullets: list[str | None] = []
        current: str | None = None
        for line in self.prose[document].splitlines():
            if match := HEADER_BULLET.match(line):
                current = match.group(1)
            elif not line.startswith(' '):
                current = None
            bullets.append(current)
        return bullets

    def header_lines(self, document: Path, body_from: int) -> list[tuple[int, str | None]]:
        """The `Updated:` lines above the body: where each stands, and its date."""
        header = self.prose[document].splitlines()[: body_from - 1]
        return [(at, match.group(1)) for at, line in enumerate(header, 1) if (match := HEADER_LINE.match(line))]

    def note_lines(self, document: Path) -> set[int]:
        """The lines that belong to a dated note."""
        noted: set[int] = set()
        inside = False
        for at, line in enumerate(self.prose[document].splitlines(), 1):
            inside = bool(QUOTED.match(line)) and (inside or bool(NOTE.match(line)))
            if inside:
                noted.add(at)
        return noted


@dataclass(frozen=True)
class Finding:
    """A reference that lands nowhere, or a header's line that fails: where, what it says, and why."""

    document: str
    line: int
    text: str
    why: str

    def __str__(self) -> str:
        return f'{self.document}:{self.line}: {self.text} {self.why}'


@dataclass(frozen=True)
class Sweep:
    """What one pass over a tree checked, and what it found.

    `checked` counts the references resolved -- a frozen body's are not among
    them, outside its notes -- and is what keeps a pass over a tree that yielded nothing from
    reading as a clean one.
    """

    checked: int
    dangling: list[Finding]


STATUS_WHY = 'is not a status word rfc.md §3.1 defines, so whether the body is frozen is unknown'
HEADER_LINE_WHY = 'is a new line in the header, where rfc.md §5.3 puts the record in a note under the passage'


def sweep(root: Path) -> Sweep:
    """Every finding, in document order, and how many references were checked."""
    corpus = Corpus(root)
    checked = 0
    found: list[Finding] = []
    for document in corpus.documents:
        references = list(corpus.references(document))
        frozen_from: int | None = None
        if status := corpus.status(document):
            line, word, body_from = status
            if word in FROZEN:
                frozen_from = body_from
            elif word not in LIVE:
                found.append(Finding(str(document.relative_to(corpus.root)), line, f'Status: {word}', STATUS_WHY))
            found.extend(
                Finding(str(document.relative_to(corpus.root)), at, f'Updated: {date or "undated"}', HEADER_LINE_WHY)
                for at, date in corpus.header_lines(document, body_from)
                if date is None or date > LAST_HEADER_LINE
            )
        if frozen_from is not None:
            # The accepted text is not resolved; it is read for the citations a record of it may restate.
            notes = corpus.note_lines(document)
            bullets = corpus.header_bullets(document)
            accepted = [ref for ref in references if ref.line >= frozen_from and ref.line not in notes]
            carried = {(ref.target, ref.section) for ref in accepted if ref.name}
            records = notes | {at for at, bullet in enumerate(bullets, 1) if bullet == 'Updated'}
            references = [
                ref
                for ref in references
                if (ref.line < frozen_from or ref.line in notes)
                and not (ref.name and ref.line in records and (ref.target, ref.section) in carried)
            ]
        checked += len(references)
        for ref in references:
            if ref.target is None:
                why = 'names no document the sweep reads, or more than one'
            elif ref.section in corpus.sections[ref.target]:
                continue
            else:
                why = f'lands nowhere in {ref.target.relative_to(corpus.root)}'
                if not ref.name:
                    why += ' (a bare number is read against its own document)'
            found.append(Finding(str(ref.document), ref.line, ref.text, why))
    return Sweep(checked, found)


def test_every_section_reference_in_the_prose_lands() -> None:
    result = sweep(ROOT)
    assert result.checked > 0, 'the sweep read no reference at all'
    assert result.dangling == [], [str(finding) for finding in result.dangling]


@pytest.mark.parametrize('chapter', ['2', '3'])
def test_every_runbook_of_operations_is_a_section_of_its_own_lines(chapter: str) -> None:
    """Each opens at its own label and holds the whole of its list item, and nothing after it."""
    text = (ROOT / 'docs' / 'operations.md').read_text()
    lines = text.split('\n')
    whole = section_lines(text, f'§{chapter}')
    assert not isinstance(whole, str)
    opening = [
        (at, match.group(1))
        for at in range(whole[0], whole[1] + 1)
        if (match := re.match(rf'- +\*\*§({chapter}\.\d+) ', lines[at - 1]))
    ]
    assert opening
    for (label, number), (following, _) in pairwise([*opening, (whole[1] + 1, '')]):
        found = section_lines(text, f'§{number}')
        assert not isinstance(found, str), number
        first, last = found
        assert first == label and last < following, number
        assert all(not line or line.startswith(' ') for line in lines[first:last]), number
        assert last == following - 1 or re.match(r'\S', lines[last]), number


def test_two_numbers_a_claim_calls_disjoint_share_no_line_of_a_document() -> None:
    """`OwnedPath.overlaps` tells two numbers apart by themselves, without reading the document."""
    corpus = Corpus(ROOT)
    for document in corpus.documents:
        name = str(document.relative_to(corpus.root))
        placed = [
            (OwnedPath(name, f'§{number}'), place)
            for number, places in sections(document.read_text()).items()
            for place in places
        ]
        colliding = [
            f'{one} {lines} and {other} {others}'
            for (one, lines), (other, others) in combinations(placed, 2)
            if lines[0] <= others[1] and others[0] <= lines[1] and not one.overlaps(other)
        ]
        assert colliding == [], (
            'each pair shares a line and neither number is a part of the other: '
            'a heading that opens with a number, and a bold **§N that opens a paragraph or a list item, '
            f"is read as section N (docs/style/README.md, 'Comments and docs'): {colliding}"
        )


# --------------------------------------------------------------------------
# What the sweep reads a reference as, on documents written for the purpose.
# --------------------------------------------------------------------------


def _tree(root: Path, documents: dict[str, str]) -> Path:
    """A root holding each document at the path given, relative to it."""
    for name, text in documents.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def test_a_bare_reference_is_read_against_its_own_document(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            'docs/a.md': '# A\n\n## 1. One\n\nSee §1 and §2.\n',
            'docs/b.md': '# B\n\n## 2. Two\n\nSee §2.\n',
        },
    )
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/a.md:5: §2 lands nowhere in docs/a.md (a bare number is read against its own document)',
    ]


def test_a_named_reference_is_read_against_the_document_it_names(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            'docs/a.md': '# A\n\n## 3. Three\n\nSee b.md §2, b.md §3, [b](b.md) §2, §2 of b.md and nope.md §1.\n',
            'docs/b.md': '# B\n\n## 2. Two\n',
        },
    )
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/a.md:5: b.md §3 lands nowhere in docs/b.md',
        'docs/a.md:5: nope.md §1 names no document the sweep reads, or more than one',
    ]


def test_a_chain_and_a_possessive_hang_off_the_name_before_them(tmp_path: Path) -> None:
    clause = 'a clause that runs on for longer than the window a name reaches across, ' * 3
    root = _tree(
        tmp_path,
        {
            'docs/a.md': f"# A\n\nSee b.md §2 and §2.1, then its §2.2 -- {clause}that document's §2.3.\n\nAlone, its §2.4.\n",
            'docs/b.md': '# B\n\n## 2. Two\n\n### 2.1 A\n\n### 2.2 B\n\n### 2.3 C\n',
        },
    )
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/a.md:5: §2.4 lands nowhere in docs/a.md (a bare number is read against its own document)',
    ]


def test_a_numbered_list_item_under_a_heading_is_addressable(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {'docs/a.md': '# A\n\n## 0. Rules\n\n1.  First.\n2.  Second.\n\n## 1. One\n\nSee §0.2, §0.3 and §1.1.\n'},
    )
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/a.md:10: §0.3 lands nowhere in docs/a.md (a bare number is read against its own document)',
        'docs/a.md:10: §1.1 lands nowhere in docs/a.md (a bare number is read against its own document)',
    ]


def test_a_list_under_a_heading_with_numbered_subheadings_is_not_addressable(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            'docs/a.md': '# A\n\n## 2. Two\n\n1.  First.\n2.  Second.\n3.  Third.\n\n### 2.1 Sub\n\nSee §2.1, §2.2 and §2.3.\n',
            'docs/b.md': '# B\n\n## 5. Steps\n\n1.  First.\n2.  Second.\n\n**§5.3 Third.**\n\nSee §5.1, §5.2 and §5.3.\n',
        },
    )
    # §2.1 is the heading and §5.3 the label; the list items beside them are not §N.M.
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/a.md:11: §2.2 lands nowhere in docs/a.md (a bare number is read against its own document)',
        'docs/a.md:11: §2.3 lands nowhere in docs/a.md (a bare number is read against its own document)',
        'docs/b.md:10: §5.1 lands nowhere in docs/b.md (a bare number is read against its own document)',
        'docs/b.md:10: §5.2 lands nowhere in docs/b.md (a bare number is read against its own document)',
    ]


def test_a_range_or_a_list_is_read_member_by_member(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            'docs/a.md': '# A\n\n## 1. One\n\nSee b.md §2–3, §2.1-2.9 and §§2, 2.1. Here, §1, 2026-08-24 is a date; §1, 9 is not.\n',
            'docs/b.md': '# B\n\n## 2. Two\n\n### 2.1 A\n',
        },
    )
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/a.md:5: b.md §3 in §2–3 lands nowhere in docs/b.md',
        'docs/a.md:5: b.md §2.9 in §2.1-2.9 lands nowhere in docs/b.md',
        'docs/a.md:5: §9 in §1, 9 lands nowhere in docs/a.md (a bare number is read against its own document)',
    ]


def test_code_is_quoted_and_not_referenced(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {'docs/a.md': '# A\n\nWas `§9`, and `b.md §9` too.\n\n```\n§9 in a fence\n```\n\nBut §9 here.\n'},
    )
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/a.md:9: §9 lands nowhere in docs/a.md (a bare number is read against its own document)',
    ]


ACCEPTED = (
    '# RFC 001: Frozen\n\n'
    '*   **Status:** {status}, 2026-09-01. The argument is §1; the mechanism is\n'
    '    rfc-002 §{status_cites}.\n'
    '*   **Created:** 2026-09-01\n'
    '*   **Updated:** 2026-09-14 -- §1 cites rfc-002 §{updated_cites}, which rfc-002 has\n'
    '    since renumbered.\n\n'
    '## 1. Context\n\nThe mechanism is rfc-002 §9. Here, §7 says why.\n'
)
CITED = '# RFC 002: Cited\n\n*   **Status:** Accepted, 2026-09-01.\n\n## 2. Two\n'


def test_an_accepted_rfc_is_checked_in_its_header_and_not_its_accepted_text(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            'docs/rfc/rfc-001-frozen.md': ACCEPTED.format(status='Accepted', status_cites='2', updated_cites='9'),
            'docs/rfc/rfc-002-cited.md': CITED,
        },
    )
    # The body's `rfc-002 §9` and bare `§7` are frozen; the `Updated:` line restating §9 decodes it.
    assert sweep(root).dangling == []

    # The same body under Proposed is live text, and both land nowhere.
    frozen = root / 'docs' / 'rfc' / 'rfc-001-frozen.md'
    frozen.write_text(ACCEPTED.format(status='Proposed', status_cites='2', updated_cites='9'))
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/rfc/rfc-001-frozen.md:6: rfc-002 §9 lands nowhere in docs/rfc/rfc-002-cited.md',
        'docs/rfc/rfc-001-frozen.md:11: rfc-002 §9 lands nowhere in docs/rfc/rfc-002-cited.md',
        'docs/rfc/rfc-001-frozen.md:11: §7 lands nowhere in docs/rfc/rfc-001-frozen.md'
        ' (a bare number is read against its own document)',
    ]


def test_a_header_restates_only_the_number_its_body_carries(tmp_path: Path) -> None:
    root = _tree(tmp_path, {'docs/rfc/rfc-002-cited.md': CITED})
    frozen = root / 'docs' / 'rfc' / 'rfc-001-frozen.md'

    # An `Updated:` line restating a number the body does not cite is a dangling reference.
    frozen.write_text(ACCEPTED.format(status='Accepted', status_cites='2', updated_cites='8'))
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/rfc/rfc-001-frozen.md:6: rfc-002 §8 lands nowhere in docs/rfc/rfc-002-cited.md'
    ]

    # A stale number outside the `Updated:` line is one too, whatever the body carries.
    frozen.write_text(ACCEPTED.format(status='Implemented', status_cites='9', updated_cites='9'))
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/rfc/rfc-001-frozen.md:4: rfc-002 §9 lands nowhere in docs/rfc/rfc-002-cited.md'
    ]


NOTED = (
    '# RFC 001: Frozen\n\n*   **Status:** Accepted, 2026-09-01.\n\n'
    '## 1. Context\n\n*   The mechanism is rfc-002 §9. Here, §7 says why.\n\n'
    '    > **Updated:** 2026-12-24. This cites rfc-002 §{restated},\n'
    '    > which is now §{now} of\n'
    '    > rfc-002.\n\n'
    '> A quotation of rfc-002 §8, which is accepted text.\n'
)


def test_a_note_in_an_accepted_body_is_live_and_restates_only_what_the_body_carries(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {'docs/rfc/rfc-001-frozen.md': NOTED.format(restated='9', now='2'), 'docs/rfc/rfc-002-cited.md': CITED},
    )
    assert sweep(root).dangling == []

    # What the note alone cites is resolved, across the wrap of its block quote.
    frozen = root / 'docs' / 'rfc' / 'rfc-001-frozen.md'
    frozen.write_text(NOTED.format(restated='5', now='3'))
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/rfc/rfc-001-frozen.md:9: rfc-002 §5 lands nowhere in docs/rfc/rfc-002-cited.md',
        'docs/rfc/rfc-001-frozen.md:10: rfc-002 §3 lands nowhere in docs/rfc/rfc-002-cited.md',
    ]


def test_a_header_gains_no_updated_line(tmp_path: Path) -> None:
    line = '*   **Updated:** {date} §1 moved.\n'
    root = _tree(
        tmp_path,
        {
            'docs/rfc/rfc-001-frozen.md': '# RFC 001: Frozen\n\n*   **Status:** Accepted, 2026-09-01.\n'
            + line.format(date=f'{LAST_HEADER_LINE}.')
            + line.format(date='2026-12-24 --')
            + line.format(date='Later,')
            + '\n## 1. Context\n\n'
            + line.format(date='2026-12-24.'),
        },
    )
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/rfc/rfc-001-frozen.md:5: Updated: 2026-12-24 is a new line in the header,'
        ' where rfc.md §5.3 puts the record in a note under the passage',
        'docs/rfc/rfc-001-frozen.md:6: Updated: undated is a new line in the header,'
        ' where rfc.md §5.3 puts the record in a note under the passage',
    ]


def test_a_status_word_outside_the_defined_set_is_reported_and_freezes_nothing(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            'docs/rfc/rfc-001-frozen.md': ACCEPTED.format(status='Acepted', status_cites='2', updated_cites='9'),
            'docs/rfc/rfc-002-cited.md': CITED,
        },
    )
    assert [str(f) for f in sweep(root).dangling] == [
        'docs/rfc/rfc-001-frozen.md:3: Status: Acepted is not a status word rfc.md §3.1 defines,'
        ' so whether the body is frozen is unknown',
        'docs/rfc/rfc-001-frozen.md:6: rfc-002 §9 lands nowhere in docs/rfc/rfc-002-cited.md',
        'docs/rfc/rfc-001-frozen.md:11: rfc-002 §9 lands nowhere in docs/rfc/rfc-002-cited.md',
        'docs/rfc/rfc-001-frozen.md:11: §7 lands nowhere in docs/rfc/rfc-001-frozen.md'
        ' (a bare number is read against its own document)',
    ]
