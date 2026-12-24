"""The memory directory, on real directories: which paths are notes, what a write replaces and refuses, and what a silent directory answers.

A case that needs the filesystem to stop answering stops one call of it, the
flush before a write's rename or the read of the filesystem's own state, and
lets it go again before it ends.
"""

from __future__ import annotations

import ast
import hashlib
import os
import sys
import threading
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path

import pytest

from kluster.components.apps.memhub import store
from kluster.components.apps.memhub.store import Document, Refused, Store, Unavailable

SOURCE = 'a-connector'


def note(name: str = 'a note', description: str = 'what it says', body: str = 'The body.', extra: str = '') -> str:
    return f'---\nname: {name}\ndescription: {description}\n{extra}---\n\n{body}\n'


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree(root: Path) -> dict[str, bytes]:
    """Every file under `root`, hidden ones included, with its bytes."""
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*') if path.is_file()}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    directory = tmp_path / 'memory'
    directory.mkdir()
    return directory


@pytest.fixture
def notes(root: Path) -> Store:
    """A store whose deadline no stall reaches before the case's own bound does."""
    return Store(root, deadline=3600)


# Paths


@pytest.mark.parametrize(
    'path',
    [
        '',
        '.md',
        '/etc/passwd.md',
        '../outside.md',
        'below/../../outside.md',
        './a.md',
        'below//a.md',
        '.obsidian/a.md',
        '.syncthing.a.md',
        'a.txt',
        'a.md/',
        'a\0.md',
        'a\n.md',
        '\ud800.md',
        'a' * 253 + '.md',
    ],
)
def test_a_path_that_names_no_note_is_neither_read_nor_written(root: Path, notes: Store, path: str) -> None:
    (root / 'below').mkdir()
    (root.parent / 'outside.md').write_text(note())
    before = tree(root.parent)

    with pytest.raises(Refused):
        notes.read(path)
    with pytest.raises(Refused):
        notes.write(path, note(body='Another.'), source=SOURCE)

    assert tree(root.parent) == before


@pytest.mark.parametrize('path', ['link.md', 'linked/outside.md', 'below/linked/outside.md'])
def test_a_link_is_followed_at_no_depth(root: Path, notes: Store, path: str) -> None:
    outside = root.parent / 'outside'
    outside.mkdir()
    (outside / 'outside.md').write_text(note())
    (root / 'below').mkdir()
    (root / 'link.md').symlink_to(outside / 'outside.md')
    (root / 'linked').symlink_to(outside)
    (root / 'below' / 'linked').symlink_to(outside)
    before = tree(outside)

    with pytest.raises(Refused):
        notes.read(path)
    with pytest.raises(Refused):
        notes.write(path, note(body='Another.'), source=SOURCE, expected_hash=digest(outside / 'outside.md'))
    with pytest.raises(Refused):
        notes.write(path, note(body='Another.'), source=SOURCE)

    assert tree(outside) == before
    assert notes.index().notes == []


def test_what_is_no_file_is_not_read(root: Path, notes: Store) -> None:
    (root / 'directory.md').mkdir()
    os.mkfifo(root / 'pipe.md')

    for path in ('directory.md', 'pipe.md'):
        with pytest.raises(Refused):
            notes.read(path)
    assert notes.index().notes == []


# Writes


def test_a_note_written_is_the_note_read(root: Path, notes: Store) -> None:
    (root / 'below').mkdir()
    created = notes.write('below/a.md', note(), source=SOURCE)
    first = notes.read('below/a.md')
    replaced = notes.write('below/a.md', first.content.replace('body', 'text'), source=SOURCE, expected_hash=first.hash)

    assert first.hash == created == hashlib.sha256(first.content.encode()).hexdigest()
    assert notes.read('below/a.md') == Document('below/a.md', first.content.replace('body', 'text'), replaced)


def test_a_new_note_is_readable_by_all_and_a_replaced_one_keeps_its_mode(root: Path, notes: Store) -> None:
    previous = os.umask(0o077)
    try:
        created = notes.write('a.md', note(), source=SOURCE)
        assert (root / 'a.md').stat().st_mode & 0o777 == 0o644

        (root / 'a.md').chmod(0o600)
        notes.write('a.md', note(body='Another.'), source=SOURCE, expected_hash=created)
        assert (root / 'a.md').stat().st_mode & 0o777 == 0o600
    finally:
        os.umask(previous)


def test_a_stale_hash_is_refused_with_the_current_one(root: Path, notes: Store) -> None:
    stale = notes.write('a.md', note(), source=SOURCE)
    (root / 'a.md').write_text(note(body='Written by another machine.'))
    before = tree(root)

    with pytest.raises(Refused, match=digest(root / 'a.md')):
        notes.write('a.md', note(body='Another.'), source=SOURCE, expected_hash=stale)

    assert tree(root) == before


def test_a_note_that_exists_is_not_created_again(root: Path, notes: Store) -> None:
    (root / 'a.md').write_text(note())
    before = tree(root)

    with pytest.raises(Refused):
        notes.write('a.md', note(body='Another.'), source=SOURCE)

    assert tree(root) == before


def test_a_note_that_is_gone_is_not_replaced(root: Path, notes: Store) -> None:
    known = notes.write('a.md', note(), source=SOURCE)
    (root / 'a.md').unlink()

    with pytest.raises(Refused):
        notes.write('a.md', note(), source=SOURCE, expected_hash=known)

    assert tree(root) == {}


def test_of_many_creators_of_one_name_one_wins(root: Path, notes: Store) -> None:
    writers = 8
    together = threading.Barrier(writers)

    def write(writer: int) -> str | None:
        together.wait()
        try:
            return notes.write('a.md', note(body=f'Writer {writer}.'), source=SOURCE)
        except Refused:
            return None

    with ThreadPoolExecutor(writers) as threads:
        won = [written for written in threads.map(write, range(writers)) if written is not None]

    assert won == [digest(root / 'a.md')]
    assert set(tree(root)) == {'a.md'}


def test_a_writer_that_compared_holds_off_a_second_writer_on_the_same_hash(
    root: Path, notes: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = notes.write('a.md', note(body='First.'), source=SOURCE)

    with ThreadPoolExecutor(1) as threads, stopped(monkeypatch, 'rename', first_only=True) as entered:
        first = threads.submit(notes.write, 'a.md', note(body='One.'), source=SOURCE, expected_hash=known)
        entered.wait()
        # The first writer has compared and not renamed, and the second waits for it until its own time is up.
        notes.deadline = 1
        with pytest.raises(Unavailable):
            notes.write('a.md', note(body='Two.'), source=SOURCE, expected_hash=known)

    assert first.result() == digest(root / 'a.md')
    assert 'One.' in (root / 'a.md').read_text()


@pytest.mark.parametrize('name', ['a?.md', 'a:b.md', 'a\\b.md', 'con.md', 'Lpt1.x.md'])
def test_a_name_another_machine_cannot_hold_is_given_to_no_new_note(root: Path, notes: Store, name: str) -> None:
    with pytest.raises(Refused):
        notes.write(name, note(), source=SOURCE)
    assert tree(root) == {}

    (root / name).write_text(note())
    held = notes.read(name)
    notes.write(name, note(body='Another.'), source=SOURCE, expected_hash=held.hash)

    assert 'Another.' in (root / name).read_text()


@pytest.mark.parametrize(('there', 'new'), [('Notes.md', 'notes.md'), ('caf\u00e9.md', 'cafe\u0301.md')])
def test_a_new_note_that_is_one_file_with_another_on_some_machines_is_refused(
    root: Path, notes: Store, there: str, new: str
) -> None:
    (root / there).write_text(note())

    with pytest.raises(Refused):
        notes.write(new, note(body='Another.'), source=SOURCE)

    assert set(tree(root)) == {there}


def test_a_full_directory_takes_no_new_note_and_still_replaces_one(
    root: Path, notes: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, 'MAX_NOTES', 2)
    (root / 'below').mkdir()
    notes.write('below/a.md', note(), source=SOURCE)
    known = notes.write('b.md', note(), source=SOURCE)

    with pytest.raises(Refused):
        notes.write('c.md', note(), source=SOURCE)
    notes.write('b.md', note(body='Another.'), source=SOURCE, expected_hash=known)

    assert set(tree(root)) == {'below/a.md', 'b.md'}


@pytest.mark.parametrize('path', ['MEMORY.md', 'a.sync-conflict-20261224-101010-ABCDEFG.md'])
def test_a_file_another_program_keeps_is_not_written(root: Path, notes: Store, path: str) -> None:
    (root / path).write_text(note())
    before = tree(root)

    with pytest.raises(Refused):
        notes.write(path, note(body='Another.'), source=SOURCE, expected_hash=digest(root / path))

    assert tree(root) == before


def test_a_note_over_the_size_bound_is_not_written(root: Path, notes: Store) -> None:
    notes.write('a.md', note(body='a' * (store.MAX_BYTES - 200)), source=SOURCE)

    with pytest.raises(Refused):
        notes.write('b.md', note(body='a' * store.MAX_BYTES), source=SOURCE)

    assert set(tree(root)) == {'a.md'}


# Front matter


@pytest.mark.parametrize(
    'content',
    [
        '',
        'No front matter.\n',
        '---\nname: a\ndescription: b\n',
        '---\n---\n',
        '---\n- name\n- description\n---\n',
        '---\nname: [\n---\n',
        '---\ndescription: b\n---\n',
        '---\nname: a\n---\n',
        '---\nname: ""\ndescription: b\n---\n',
        note(name='a' * (store.MAX_NAME + 1)),
        note(description='a' * (store.MAX_DESCRIPTION + 1)),
        note(description='|\n  two\n  lines'),
        note(extra=f'more: {"a" * store.MAX_FRONT_MATTER}\n'),
        '---\nname: 12\ndescription: b\n---\n',
        note(extra='name: twice\n'),
        note(extra='status: 1\n'),
        note(extra='valid_until: soon\n'),
        note(extra='valid_until: 2026-13-01\n'),
        note(extra='requires: a\n'),
        note(extra='requires: [1]\n'),
        note(extra='count: !!int ""\n'),
        note(extra=f'deep: {"[" * 5000}{"]" * 5000}\n'),
        note(
            extra='a: &a [x, x]\n'
            + ''.join(f'{b}: &{b} [{", ".join([f"*{a}"] * 9)}]\n' for a, b in pairwise('abcdefghijk'))
        ),
        '---\n{name: a, description: b}\n---\n',
        note(body='\ud800'),
    ],
)
def test_a_note_without_the_front_matter_a_note_has_is_not_written(root: Path, notes: Store, content: str) -> None:
    with pytest.raises(Refused):
        notes.write('a.md', content, source=SOURCE)

    assert tree(root) == {}


def test_the_other_keys_of_a_note_are_taken_as_they_are_typed(notes: Store) -> None:
    content = note(
        extra='status: active\nvalid_until: 2027-01-31\nrequires: [a, b]\nmachine: any\n' + f'source: "{SOURCE}"\n'
    )
    notes.write('a.md', content, source=SOURCE)

    assert notes.read('a.md').content == content


def test_a_file_without_front_matter_is_replaced_without_or_given_some(root: Path, notes: Store) -> None:
    (root / 'a.md').write_text('Bare.\n')

    known = notes.write('a.md', 'Still bare.\n', source=SOURCE, expected_hash=digest(root / 'a.md'))
    assert known == digest(root / 'a.md')
    assert (root / 'a.md').read_text() == 'Still bare.\n'

    known = notes.write('a.md', note(), source=SOURCE, expected_hash=known)
    signed = (root / 'a.md').read_text()
    assert SOURCE in signed

    with pytest.raises(Refused):
        notes.write('a.md', 'Bare again.\n', source=SOURCE, expected_hash=known)
    assert tree(root) == {'a.md': signed.encode()}


@pytest.mark.parametrize(
    ('sent', 'written'),
    [
        ('', 'source: "a-connector"\n'),
        ('source: another\n', 'source: "a-connector"\n'),
        ('source: "another"  # mine\nstatus: active\n', 'source: "a-connector"  # mine\nstatus: active\n'),
        ('source:\nstatus: active\n', 'source: "a-connector"\nstatus: active\n'),
        ('source: |\n  two\n  lines\nstatus: active\n', 'source: "a-connector"\nstatus: active\n'),
        ('source:\n  - another\n  - one\nstatus: active\n', 'source: "a-connector"\nstatus: active\n'),
        ('"source": another\n', 'source: "a-connector"\n'),
        ('# kept\nstatus:   "active"\n', '# kept\nstatus:   "active"\nsource: "a-connector"\n'),
    ],
)
def test_the_source_of_a_note_is_the_writer_s_whatever_it_was_sent_as(notes: Store, sent: str, written: str) -> None:
    notes.write('a.md', note(extra=sent), source=SOURCE)

    assert notes.read('a.md').content == note(extra=written)


@pytest.mark.parametrize('extra', ['? source\n: another\n', 'source: another\nsource: again\n', 'kept: 1\n...\n'])
def test_a_note_whose_source_cannot_be_set_is_not_written(root: Path, notes: Store, extra: str) -> None:
    with pytest.raises(Refused):
        notes.write('a.md', note(extra=extra), source=SOURCE)

    assert tree(root) == {}


# The index and the search


def test_the_index_names_every_note_and_every_conflict_copy(root: Path, notes: Store) -> None:
    (root / 'below').mkdir()
    (root / 'below' / 'b.md').write_text(note('b', 'the second'))
    (root / 'a.md').write_text(note('a', 'the first'))
    (root / 'bare.md').write_text('No front matter.\n')
    (root / 'broken.md').write_text('---\nname: [\n---\n')
    (root / 'numbered.md').write_text('---\nname: 12\ndescription: a number\n---\n')
    (root / 'latin.md').write_bytes(b'---\nname: caf\xe9\ndescription: d\n---\n')
    (root / 'large.md').write_text(note(body='a' * store.MAX_BYTES))
    (root / 'a.sync-conflict-20261224-101010-ABCDEFG.md').write_text(note())
    (root / '.syncthing.a.md.tmp').write_text(note())
    (root / '.hidden').mkdir()
    (root / '.hidden' / 'c.md').write_text(note())
    (root / 'a.txt').write_text(note())

    index = notes.index()

    assert [(each.path, each.name, each.description) for each in index.notes] == [
        ('a.md', 'a', 'the first'),
        ('bare.md', None, None),
        ('below/b.md', 'b', 'the second'),
        ('broken.md', None, None),
        ('large.md', None, None),
        ('latin.md', 'caf\N{REPLACEMENT CHARACTER}', 'd'),
        ('numbered.md', None, 'a number'),
    ]
    assert index.conflicts == ['a.sync-conflict-20261224-101010-ABCDEFG.md']


def test_a_long_name_and_description_are_cut_in_a_listing_and_searched_whole(root: Path, notes: Store) -> None:
    (root / 'a.md').write_text(note('n' * store.MAX_NAME + 'eedle', 'd' * store.MAX_DESCRIPTION + 'needle'))

    (listed,) = notes.index().notes
    (hit,) = notes.search('needle').hits

    assert listed.name == hit.name == 'n' * store.MAX_NAME + store.CUT
    assert listed.description == hit.description == 'd' * store.MAX_DESCRIPTION + store.CUT


def test_what_cannot_be_opened_hides_nothing_else(root: Path, notes: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    (root / 'a.md').write_text(note())
    (root / 'closed.md').write_text(note())
    (root / 'shut').mkdir()
    (root / 'shut' / 'b.md').write_text(note())
    real = os.open

    def refuse(path: str | Path, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if path in ('closed.md', 'shut'):
            raise PermissionError(13, 'Permission denied')
        return real(path, flags, mode, dir_fd=dir_fd)

    # Replaced rather than its mode taken away, which stops no one who runs the suite as root.
    monkeypatch.setattr(os, 'open', refuse)

    assert [(each.path, each.name) for each in notes.index().notes] == [('a.md', 'a note'), ('closed.md', None)]


def test_a_root_that_cannot_be_opened_is_unavailable(root: Path, notes: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    real = os.open

    def refuse(path: str | Path, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if path == root:
            raise PermissionError(13, 'Permission denied')
        return real(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, 'open', refuse)

    with pytest.raises(Unavailable):
        notes.index()


def test_a_note_without_front_matter_and_a_conflict_copy_are_read(root: Path, notes: Store) -> None:
    for path in ('bare.md', 'a.sync-conflict-20261224-101010-ABCDEFG.md'):
        (root / path).write_text('No front matter.\n')
        assert notes.read(path).content == 'No front matter.\n'


def test_a_note_that_cannot_be_handed_over_as_it_is_is_not_read(root: Path, notes: Store) -> None:
    (root / 'latin.md').write_bytes(b'caf\xe9\n')
    (root / 'large.md').write_text('a' * (store.MAX_BYTES + 1))

    for path in ('latin.md', 'large.md', 'missing.md', 'missing/a.md'):
        with pytest.raises(Refused):
            notes.read(path)


# The rules


def test_each_import_of_the_rules_gives_way_to_the_file_it_names(root: Path, notes: Store) -> None:
    (root / 'global').mkdir()
    (root / 'global' / 'rules.md').write_text('First.\n@one.md\nSee @one.md, and mail a@one.md.\n@../two.md\r\nLast.')
    (root / 'global' / 'one.md').write_text(note(body='@three.md'))
    (root / 'two.md').write_text('Two \\1.\n')
    (root / 'global' / 'three.md').write_text('Three.\n')

    rules = notes.rules('global/rules.md', 10_000)

    assert rules.text == f'First.\n{note(body="@three.md")}See @one.md, and mail a@one.md.\nTwo \\1.\r\nLast.'
    assert rules.files == ['global/rules.md', 'global/one.md', 'two.md']
    assert rules.left == []


@pytest.mark.parametrize(
    'written',
    [
        '../../two.md',
        '/two.md',
        'missing.md',
        'missing/a.md',
        'note.txt',
        'directory.md',
        'link.md',
        'linked/two.md',
        'latin.md',
        'shut.md',
        'rules.md',
        'taken.md',
    ],
)
def test_an_import_that_cannot_be_taken_is_named_and_the_rest_is_loaded(
    root: Path, notes: Store, monkeypatch: pytest.MonkeyPatch, written: str
) -> None:
    below = root / 'global'
    (below / 'directory.md').mkdir(parents=True)
    # An import that leaves the root is not one of the root's own file of that name.
    (root.parent / 'two.md').write_text('Outside.\n')
    (root / 'two.md').write_text('Two.\n')
    (below / 'link.md').symlink_to(root / 'two.md')
    (below / 'linked').symlink_to(root)
    (below / 'latin.md').write_bytes(b'caf\xe9\n')
    for name in ('note.txt', 'shut.md', 'taken.md', 'last.md'):
        (below / name).write_text(f'{name}\n')
    (below / 'rules.md').write_text(f'@taken.md\n@{written}\n@last.md\n')
    real = os.open

    def refuse(path: str | Path, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if path == 'shut.md':
            raise PermissionError(13, 'Permission denied')
        return real(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, 'open', refuse)

    rules = notes.rules('global/rules.md', 10_000)

    assert rules.text == f'taken.md\n@{written}\nlast.md\n'
    assert rules.files == ['global/rules.md', 'global/taken.md', 'global/last.md']
    assert [each.path for each in rules.left] == [written]


def test_rules_that_are_not_there_are_refused(notes: Store) -> None:
    with pytest.raises(Refused):
        notes.rules('rules.md', 10_000)


def test_the_rules_take_the_imports_there_is_room_for(root: Path, notes: Store) -> None:
    (root / 'rules.md').write_text('@large.md\n@small.md\n')
    (root / 'large.md').write_text('a' * 1000)
    (root / 'small.md').write_text('Small.\n')

    rules = notes.rules('rules.md', 1000)

    assert rules.text == '@large.md\nSmall.\n'
    assert [each.path for each in rules.left] == ['large.md']


def test_a_rules_file_that_is_over_the_room_by_itself_is_cut(root: Path, notes: Store) -> None:
    (root / 'rules.md').write_text('a' * 1000 + '"' * 1000)

    text = notes.rules('rules.md', 1500).text

    assert store.weight(text) <= 1500
    assert text.startswith('a' * 900)
    assert text.endswith(store.CUT)


def test_a_search_answers_the_notes_that_hold_every_word_best_first(root: Path, notes: Store) -> None:
    (root / 'body.md').write_text(note('one', 'about', 'Nothing here.\nThe Tunnel to the gateway.\n'))
    (root / 'description.md').write_text(note('two', 'the tunnel', 'A gateway.'))
    (root / 'name.md').write_text(note('TUNNEL of the gateway', 'about'))
    (root / 'half.md').write_text(note('tunnel', 'about'))
    (root / 'tunnel-gateway.md').write_text('No front matter.\n')

    found = notes.search('tunnel  Gateway')

    assert [(hit.path, hit.line) for hit in found.hits] == [
        ('name.md', None),
        ('tunnel-gateway.md', None),
        ('description.md', 'A gateway.'),
        ('body.md', 'The Tunnel to the gateway.'),
    ]
    assert found.omitted == 0


def test_a_search_finds_a_word_written_without_spaces_around_it(root: Path, notes: Store) -> None:
    (root / 'a.md').write_text(note('a', 'b', '隧道通向网关。'))

    assert [hit.line for hit in notes.search('网关').hits] == ['隧道通向网关。']


def test_a_line_longer_than_a_search_shows_is_cut_around_the_word(root: Path, notes: Store) -> None:
    (root / 'a.md').write_text(note('a', 'b', f'{"x" * 5000} needle {"y" * 5000}'))

    (hit,) = notes.search('needle').hits

    assert hit.line is not None
    assert 'needle' in hit.line
    assert len(hit.line) < 500


def test_a_search_says_how_many_notes_it_leaves_out(root: Path, notes: Store) -> None:
    for number in range(store.MAX_HITS + 3):
        (root / f'{number}.md').write_text(note(body='needle'))

    found = notes.search('needle')

    assert (len(found.hits), found.omitted) == (store.MAX_HITS, 3)


@pytest.mark.parametrize('query', ['', ' \n', 'a ' * store.MAX_QUERY], ids=['empty', 'of space', 'too long'])
def test_a_search_without_a_word_or_too_long_is_refused(notes: Store, query: str) -> None:
    with pytest.raises(Refused):
        notes.search(query)


def test_a_note_replaced_or_taken_away_by_another_program_is_seen_at_the_next_call(root: Path, notes: Store) -> None:
    """The replacement is Syncthing's: a file renamed into place, here of the same size and modification time."""
    (root / 'a.md').write_text(note(body='needle'))
    (root / 'b.md').write_text(note(body='needle'))
    assert len(notes.search('needle').hits) == 2

    times = (root / 'a.md').stat()
    (root / '.incoming').write_text(note(body='thread'))
    os.utime(root / '.incoming', ns=(times.st_atime_ns, times.st_mtime_ns))
    (root / '.incoming').replace(root / 'a.md')
    (root / 'b.md').unlink()

    assert notes.search('needle').hits == []
    assert [each.path for each in notes.index().notes] == ['a.md']


def test_a_note_written_in_place_is_seen_by_its_change_time_alone(root: Path, notes: Store) -> None:
    """The writes go on until the filesystem stamps one with another change time, since two within one tick of its clock carry the same."""
    path = root / 'a.md'
    path.write_text(note(body='needle'))
    assert len(notes.search('needle').hits) == 1

    before = path.stat()
    while path.stat().st_ctime_ns == before.st_ctime_ns:
        path.write_text(note(body='thread'))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns, after.st_ino) == (before.st_size, before.st_mtime_ns, before.st_ino)

    assert notes.search('needle').hits == []


# A write cut short, and a directory that does not answer


class Clock:
    """The store's `time`, which stands still until a case moves it."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now


@contextmanager
def stopped(monkeypatch: pytest.MonkeyPatch, call: str, *, first_only: bool = False) -> Generator[threading.Event]:
    """`os.<call>` that waits, once it is entered, until the block ends; the event says it was entered."""
    entered, released = threading.Event(), threading.Event()
    real = getattr(os, call)

    def stop(*arguments: object, **keywords: object) -> object:
        if not (first_only and entered.is_set()):
            entered.set()
            released.wait()
        return real(*arguments, **keywords)

    with monkeypatch.context() as patch:
        patch.setattr(os, call, stop)
        try:
            yield entered
        finally:
            released.set()


@pytest.mark.parametrize('replacing', [True, False], ids=['of a note', 'of a new note'])
def test_a_write_that_fails_before_its_rename_leaves_nothing_behind(
    root: Path, notes: Store, monkeypatch: pytest.MonkeyPatch, replacing: bool
) -> None:
    known = notes.write('a.md', note(), source=SOURCE) if replacing else None
    before = tree(root)

    def fail(_descriptor: int) -> None:
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(os, 'fsync', fail)
    with pytest.raises(Unavailable):
        notes.write('a.md', note(body='Another.'), source=SOURCE, expected_hash=known)

    assert tree(root) == before


def test_a_write_in_progress_shows_in_no_index_and_no_search(
    root: Path, notes: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = notes.write('a.md', note(), source=SOURCE)
    before = digest(root / 'a.md')

    with ThreadPoolExecutor(1) as threads, stopped(monkeypatch, 'fsync') as entered:
        writing = threads.submit(notes.write, 'a.md', note(body='needle'), source=SOURCE, expected_hash=known)
        entered.wait()

        assert len(tree(root)) == 2
        assert [each.path for each in notes.index().notes] == ['a.md']
        assert notes.search('needle').hits == []
        assert digest(root / 'a.md') == before

    assert writing.result() == digest(root / 'a.md')


@pytest.mark.parametrize('replacing', [True, False], ids=['of a note', 'of a new note'])
def test_a_write_whose_deadline_passes_before_its_rename_never_renames(
    root: Path, notes: Store, monkeypatch: pytest.MonkeyPatch, replacing: bool
) -> None:
    known = notes.write('a.md', note(), source=SOURCE) if replacing else None
    before = tree(root)
    clock = Clock()
    monkeypatch.setattr(store, 'time', clock)

    with ThreadPoolExecutor(1) as threads:
        with stopped(monkeypatch, 'fsync') as entered:
            writing = threads.submit(notes.write, 'a.md', note(body='Another.'), source=SOURCE, expected_hash=known)
            entered.wait()
            clock.now = notes.deadline
        with pytest.raises(Unavailable):
            writing.result()

    assert tree(root) == before


def test_a_directory_that_does_not_answer_is_unavailable_and_available_again_when_it_does(
    notes: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    with stopped(monkeypatch, 'statvfs'):
        notes.deadline = 0.1
        with pytest.raises(Unavailable):
            notes.check()

    notes.deadline = 3600
    notes.check()


def test_a_call_past_those_in_hand_is_answered_at_once(notes: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    with stopped(monkeypatch, 'statvfs'):
        notes.deadline = 0.05
        for _ in range(store.MAX_CALLS):
            with pytest.raises(Unavailable):
                notes.check()

        # One that waited in line would wait past the case's own bound.
        notes.deadline = 3600
        with pytest.raises(Unavailable):
            notes.check()


def test_a_directory_that_is_not_there_is_unavailable(tmp_path: Path) -> None:
    missing = Store(tmp_path / 'missing')

    for call in (missing.check, missing.index):
        with pytest.raises(Unavailable):
            call()


def test_the_module_imports_nothing_the_image_does_not_carry() -> None:
    """The image is the interpreter, FastMCP and PyYAML, which the program of this module runs in with no code of this repository."""
    imported = {
        name.partition('.')[0]
        for node in ast.walk(ast.parse(Path(store.__file__).read_text()))
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ''])
    }
    assert imported <= sys.stdlib_module_names | {'yaml'}
