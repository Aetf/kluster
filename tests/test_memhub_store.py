"""The memory directory, on real directories: which paths are notes, what a change does and refuses, what the index leads to, and what a silent directory answers.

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
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path

import pytest
from file_system_clock import FileSystemClock

from kluster.components.apps.memhub import store

SOURCE = 'a-connector'

#: Room for every answer a case does not mean to cut.
ROOM = 100_000


def store_of(root: Path, rules: str = 'rules.md') -> store.Store:
    """A store whose deadline no stall reaches before the case's own bound does."""
    return store.Store(root, rules=rules, deadline=3600)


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
def notes(root: Path) -> store.Store:
    return store_of(root)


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
def test_a_path_that_names_no_note_is_neither_read_nor_changed(root: Path, notes: store.Store, path: str) -> None:
    (root / 'below').mkdir()
    (root.parent / 'outside.md').write_text(note())
    before = tree(root.parent)

    with pytest.raises(store.Refused):
        notes.read(path)
    with pytest.raises(store.Refused):
        notes.write(path, note(body='Another.'), source=SOURCE)
    with pytest.raises(store.Refused):
        notes.edit(path, 'body', 'text', source=SOURCE)
    with pytest.raises(store.Refused):
        notes.delete(path, digest(root.parent / 'outside.md'))

    assert tree(root.parent) == before


@pytest.mark.parametrize('path', ['link.md', 'linked/outside.md', 'below/linked/outside.md'])
def test_a_link_is_followed_at_no_depth(root: Path, notes: store.Store, path: str) -> None:
    outside = root.parent / 'outside'
    outside.mkdir()
    (outside / 'outside.md').write_text(note())
    (root / 'below').mkdir()
    (root / 'link.md').symlink_to(outside / 'outside.md')
    (root / 'linked').symlink_to(outside)
    (root / 'below' / 'linked').symlink_to(outside)
    before = tree(outside)

    with pytest.raises(store.Refused):
        notes.read(path)
    with pytest.raises(store.Refused):
        notes.write(path, note(body='Another.'), source=SOURCE, expected_hash=digest(outside / 'outside.md'))
    with pytest.raises(store.Refused):
        notes.write(path, note(body='Another.'), source=SOURCE)
    with pytest.raises(store.Refused):
        notes.edit(path, 'body', 'text', source=SOURCE)
    with pytest.raises(store.Refused):
        notes.delete(path, digest(outside / 'outside.md'))

    assert (root / 'link.md').is_symlink()
    assert tree(outside) == before
    assert notes.index(ROOM).notes == []


def test_what_is_no_file_is_not_read(root: Path, notes: store.Store) -> None:
    (root / 'directory.md').mkdir()
    os.mkfifo(root / 'pipe.md')

    for path in ('directory.md', 'pipe.md'):
        with pytest.raises(store.Refused):
            notes.read(path)
    assert notes.index(ROOM).notes == []


# Writes


def test_a_note_written_is_the_note_read(root: Path, notes: store.Store) -> None:
    (root / 'below').mkdir()
    created = notes.write('below/a.md', note(), source=SOURCE).hash
    first = notes.read('below/a.md')
    replaced = notes.write('below/a.md', first.content.replace('body', 'text'), source=SOURCE, expected_hash=first.hash)
    edited = notes.edit('below/a.md', 'The text.', 'Edited.', source=SOURCE)

    assert first.hash == created == hashlib.sha256(first.content.encode()).hexdigest()
    assert replaced.hash == hashlib.sha256(first.content.replace('body', 'text').encode()).hexdigest()
    assert notes.read('below/a.md') == store.Document(
        'below/a.md', first.content.replace('The body.', 'Edited.'), edited.hash
    )


def test_a_new_note_is_readable_by_all_and_a_replaced_one_keeps_its_mode(root: Path, notes: store.Store) -> None:
    previous = os.umask(0o077)
    try:
        created = notes.write('a.md', note(), source=SOURCE).hash
        assert (root / 'a.md').stat().st_mode & 0o777 == 0o644

        (root / 'a.md').chmod(0o600)
        notes.write('a.md', note(body='Another.'), source=SOURCE, expected_hash=created)
        assert (root / 'a.md').stat().st_mode & 0o777 == 0o600
        notes.edit('a.md', 'Another.', 'Edited.', source=SOURCE)
        assert (root / 'a.md').stat().st_mode & 0o777 == 0o600
    finally:
        os.umask(previous)


def test_a_stale_hash_is_refused_and_the_current_one_is_not_told(root: Path, notes: store.Store) -> None:
    stale = notes.write('a.md', note(), source=SOURCE).hash
    (root / 'a.md').write_text(note(body='Written by another machine.'))
    before = tree(root)

    with pytest.raises(store.Refused) as written:
        notes.write('a.md', note(body='Another.'), source=SOURCE, expected_hash=stale)
    with pytest.raises(store.Refused) as deleted:
        notes.delete('a.md', stale)

    # A caller that had it could send it back and pass for one that read the note.
    assert digest(root / 'a.md') not in f'{written.value}{deleted.value}'
    assert tree(root) == before


def test_a_note_that_exists_is_not_created_again(root: Path, notes: store.Store) -> None:
    (root / 'a.md').write_text(note())
    before = tree(root)

    with pytest.raises(store.Refused):
        notes.write('a.md', note(body='Another.'), source=SOURCE)

    assert tree(root) == before


def test_a_note_that_is_gone_is_not_changed(root: Path, notes: store.Store) -> None:
    known = notes.write('a.md', note(), source=SOURCE).hash
    (root / 'a.md').unlink()

    with pytest.raises(store.Refused):
        notes.write('a.md', note(), source=SOURCE, expected_hash=known)
    with pytest.raises(store.Refused):
        notes.edit('a.md', 'body', 'text', source=SOURCE)
    with pytest.raises(store.Refused):
        notes.delete('a.md', known)

    assert tree(root) == {}


def test_of_many_creators_of_one_name_one_wins(root: Path, notes: store.Store) -> None:
    writers = 8
    together = threading.Barrier(writers)

    def write(writer: int) -> str | None:
        together.wait()
        try:
            return notes.write('a.md', note(body=f'Writer {writer}.'), source=SOURCE).hash
        except store.Refused:
            return None

    with ThreadPoolExecutor(writers) as threads:
        won = [written for written in threads.map(write, range(writers)) if written is not None]

    assert won == [digest(root / 'a.md')]
    assert set(tree(root)) == {'a.md'}


@pytest.mark.parametrize('name', ['a?.md', 'a:b.md', 'a\\b.md', 'con.md', 'Lpt1.x.md'])
def test_a_name_another_machine_cannot_hold_is_given_to_no_new_note(root: Path, notes: store.Store, name: str) -> None:
    with pytest.raises(store.Refused):
        notes.write(name, note(), source=SOURCE)
    assert tree(root) == {}

    (root / name).write_text(note())
    held = notes.read(name)
    notes.write(name, note(body='Another.'), source=SOURCE, expected_hash=held.hash)

    assert 'Another.' in (root / name).read_text()


@pytest.mark.parametrize(('there', 'new'), [('Notes.md', 'notes.md'), ('caf\u00e9.md', 'cafe\u0301.md')])
def test_a_new_note_that_is_one_file_with_another_on_some_machines_is_refused(
    root: Path, notes: store.Store, there: str, new: str
) -> None:
    (root / there).write_text(note())

    with pytest.raises(store.Refused):
        notes.write(new, note(body='Another.'), source=SOURCE)

    assert set(tree(root)) == {there}


def test_a_full_directory_takes_no_new_note_and_still_replaces_one(
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, 'MAX_NOTES', 2)
    (root / 'below').mkdir()
    notes.write('below/a.md', note(), source=SOURCE)
    known = notes.write('b.md', note(), source=SOURCE).hash

    with pytest.raises(store.Refused):
        notes.write('c.md', note(), source=SOURCE)
    notes.write('b.md', note(body='Another.'), source=SOURCE, expected_hash=known)

    assert set(tree(root)) == {'below/a.md', 'b.md'}


def test_a_conflict_copy_is_deleted_and_never_written(root: Path, notes: store.Store) -> None:
    copy = 'a.sync-conflict-20261224-101010-ABCDEFG.md'
    (root / copy).write_text(note())
    before = tree(root)

    with pytest.raises(store.Refused):
        notes.write(copy, note(body='Another.'), source=SOURCE, expected_hash=digest(root / copy))
    with pytest.raises(store.Refused):
        notes.edit(copy, 'body', 'text', source=SOURCE)
    assert tree(root) == before

    notes.delete(copy, digest(root / copy))
    assert tree(root) == {}


def test_a_note_over_the_size_bound_is_not_written(root: Path, notes: store.Store) -> None:
    notes.write('a.md', note(body='a' * (store.MAX_BYTES - 200)), source=SOURCE)

    with pytest.raises(store.Refused):
        notes.write('b.md', note(body='a' * store.MAX_BYTES), source=SOURCE)
    before = tree(root)
    with pytest.raises(store.Refused):
        notes.edit('a.md', 'what it says', 'b' * 300, source=SOURCE)
    assert tree(root) == before

    assert set(tree(root)) == {'a.md'}


# Edits and deletions


def test_edits_of_different_passages_made_at_once_all_land(root: Path, notes: store.Store) -> None:
    editors = 8
    notes.write('a.md', note(body='\n'.join(f'Passage {editor}.' for editor in range(editors))), source=SOURCE)
    together = threading.Barrier(editors)

    def edit(editor: int) -> None:
        together.wait()
        notes.edit('a.md', f'Passage {editor}.', f'Edited {editor}.', source=SOURCE)

    with ThreadPoolExecutor(editors) as threads:
        list(threads.map(edit, range(editors)))

    written = note(body='\n'.join(f'Edited {editor}.' for editor in range(editors)), extra=f'source: "{SOURCE}"\n')
    assert tree(root) == {'a.md': written.encode()}


@pytest.mark.parametrize(
    'old_text',
    ['', 'The body', 'Twice.', 'aa'],
    ids=['empty', 'changed since it was read', 'there twice', 'there twice over itself'],
)
def test_a_passage_that_is_not_in_one_place_is_not_edited(root: Path, notes: store.Store, old_text: str) -> None:
    (root / 'a.md').write_text(note(body='Changed by another machine. Twice. Twice. aaa'))
    before = tree(root)

    with pytest.raises(store.Refused):
        notes.edit('a.md', old_text, 'Mine.', source=SOURCE)

    assert tree(root) == before


@pytest.mark.parametrize(
    ('old_text', 'new_text'),
    [('---\nname', 'name'), ('name: a note\n', ''), ('name: a note', 'name: ['), ('body', '\ud800')],
    ids=['no front matter', 'no name', 'no YAML', 'no text'],
)
def test_an_edit_that_leaves_no_note_is_not_written(
    root: Path, notes: store.Store, old_text: str, new_text: str
) -> None:
    (root / 'a.md').write_text(note())
    before = tree(root)

    with pytest.raises(store.Refused):
        notes.edit('a.md', old_text, new_text, source=SOURCE)

    assert tree(root) == before


def test_an_edit_signs_a_note_and_leaves_a_file_without_front_matter_as_it_is(root: Path, notes: store.Store) -> None:
    (root / 'a.md').write_text(note(extra='source: another\n'))
    (root / 'bare.md').write_text('One.\r\nTwo.\r\n')

    signed = notes.edit('a.md', 'body', 'text', source=SOURCE)
    bare = notes.edit('bare.md', 'One.\r\n', '', source=SOURCE)

    assert (signed.source, bare.source) == (SOURCE, None)
    assert notes.read('a.md').content == note(body='The text.', extra=f'source: "{SOURCE}"\n')
    assert (root / 'bare.md').read_bytes() == b'Two.\r\n'


def test_the_index_and_the_rules_are_edited_and_never_deleted(root: Path, notes: store.Store) -> None:
    (root / 'memory').mkdir()
    for path in (store.INDEX_FILE, 'rules.md'):
        (root / path).write_text('One.\n')
        notes.edit(path, 'One.', 'Two.', source=SOURCE)

        with pytest.raises(store.Refused):
            notes.delete(path, digest(root / path))

        assert (root / path).read_text() == 'Two.\n'


@pytest.mark.parametrize(
    ('link', 'names_it'),
    [
        ('[网关](网关%20笔记.md)', True),
        ('[网关](%E7%BD%91%E5%85%B3%20%E7%AC%94%E8%AE%B0.md#一节)', True),
        ('[a [b]](<../memory/网关 笔记.md> "A title")', True),
        ('See [[网关 笔记]].', True),
        ('| [[../memory/网关 笔记\\|shown]] |', True),
        ('[[网关 笔记#一节|shown]]', True),
        ('@网关%20笔记.md', False),
        ('网关 笔记.md', False),
        ('[网关](../网关%20笔记.md)', False),
        ('[网关](https://example.org/memory/网关%20笔记.md)', False),
        ('[[另一篇 网关 笔记]]', False),
        ('[a](#网关) [[#网关 笔记]]', False),
    ],
)
def test_a_deletion_names_the_files_that_still_link_to_the_note(
    root: Path, notes: store.Store, link: str, names_it: bool
) -> None:
    (root / 'memory').mkdir()
    (root / 'memory' / '网关 笔记.md').write_text(note(body='[[网关 笔记]]'))
    (root / 'memory' / 'a.md').write_text(note(body=link))

    deleted = notes.delete('memory/网关 笔记.md', digest(root / 'memory' / '网关 笔记.md'))

    assert deleted.linked_from == (['memory/a.md'] if names_it else [])
    assert set(tree(root)) == {'memory/a.md'}


def test_a_deletion_names_the_file_that_imports_the_note(root: Path, notes: store.Store) -> None:
    (root / 'global').mkdir()
    (root / 'global' / 'rules.md').write_text('# Rules\n@../a.md\n')
    (root / 'a.md').write_text(note())

    assert notes.delete('a.md', digest(root / 'a.md')).linked_from == ['global/rules.md']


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
def test_a_note_without_the_front_matter_a_note_has_is_not_written(
    root: Path, notes: store.Store, content: str
) -> None:
    with pytest.raises(store.Refused):
        notes.write('a.md', content, source=SOURCE)

    assert tree(root) == {}


def test_the_other_keys_of_a_note_are_taken_as_they_are_typed(notes: store.Store) -> None:
    content = note(
        extra='status: active\nvalid_until: 2027-01-31\nrequires: [a, b]\nmachine: any\n' + f'source: "{SOURCE}"\n'
    )
    notes.write('a.md', content, source=SOURCE)

    assert notes.read('a.md').content == content


def test_a_file_without_front_matter_is_replaced_without_or_given_some(root: Path, notes: store.Store) -> None:
    (root / 'a.md').write_text('Bare.\n')

    known = notes.write('a.md', 'Still bare.\n', source=SOURCE, expected_hash=digest(root / 'a.md')).hash
    assert known == digest(root / 'a.md')
    assert (root / 'a.md').read_text() == 'Still bare.\n'

    known = notes.write('a.md', note(), source=SOURCE, expected_hash=known).hash
    signed = (root / 'a.md').read_text()
    assert SOURCE in signed

    with pytest.raises(store.Refused):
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
def test_the_source_of_a_note_is_the_writer_s_whatever_it_was_sent_as(
    notes: store.Store, sent: str, written: str
) -> None:
    notes.write('a.md', note(extra=sent), source=SOURCE)

    assert notes.read('a.md').content == note(extra=written)


@pytest.mark.parametrize('extra', ['? source\n: another\n', 'source: another\nsource: again\n', 'kept: 1\n...\n'])
def test_a_note_whose_source_cannot_be_set_is_not_written(root: Path, notes: store.Store, extra: str) -> None:
    with pytest.raises(store.Refused):
        notes.write('a.md', note(extra=extra), source=SOURCE)

    assert tree(root) == {}


# The index and the search


def test_where_there_is_no_index_every_note_is_listed_beside_every_conflict_copy(
    root: Path, notes: store.Store
) -> None:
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

    index = notes.index(ROOM)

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


def test_the_index_is_handed_over_with_the_notes_it_does_not_lead_to(root: Path, notes: store.Store) -> None:
    (root / 'memory').mkdir()
    (root / 'agents').mkdir()
    index = (
        '# Index\n'
        '- [Linked](linked.md) and [above](../above.md)\n'
        '- [An entry](entry.md) 【入口, a machine】 [[agent]]\n'
    )
    (root / store.INDEX_FILE).write_text(index)
    for path, body in {
        'above.md': '',
        'agents/agent.md': '[below](below.md)',
        'agents/below.md': '',
        'memory/linked.md': 'Leads nowhere: [loose](loose.md), as [[lone]] does.',
        'memory/entry.md': '[[Named]] and [another](Another.md)',
        'memory/named.md': '',
        'memory/another.md': '',
        'memory/loose.md': '',
        'lone.md': '',
        'linked.md': '',
    }.items():
        (root / path).write_text(note(body=body))

    handed = notes.index(ROOM)

    assert handed.text == index
    assert [each.path for each in handed.notes] == ['linked.md', 'lone.md', 'memory/loose.md']


def test_an_index_over_its_room_is_cut_and_what_only_its_end_led_to_is_listed(root: Path, notes: store.Store) -> None:
    (root / 'memory').mkdir()
    for name in ('first', 'last'):
        (root / 'memory' / f'{name}.md').write_text(note())
    (root / store.INDEX_FILE).write_text(f'- [First](first.md)\n{"a" * 1000}\n- [Last](last.md)\n')

    handed = notes.index(500)

    assert store.weight(handed.text) <= 500
    assert handed.text.startswith('- [First](first.md)\n')
    assert handed.text.endswith(store.CUT)
    assert [each.path for each in handed.notes] == ['memory/last.md']


@pytest.mark.parametrize('room', [0, 6])
def test_with_room_for_no_index_every_note_is_listed_and_the_index_among_them(
    root: Path, notes: store.Store, room: int
) -> None:
    (root / 'memory').mkdir()
    (root / 'memory' / 'a.md').write_text(note())
    (root / store.INDEX_FILE).write_text('- [A](a.md)\n' * 100)

    handed = notes.index(room)

    assert handed.text == ''
    assert [each.path for each in handed.notes] == [store.INDEX_FILE, 'memory/a.md']


def test_a_write_says_what_it_leaves_to_do_until_something_leads_to_the_note(root: Path) -> None:
    notes = store_of(root, rules='global/rules.md')
    for directory in ('global', 'memory'):
        (root / directory).mkdir()
    (root / 'global' / 'rules.md').write_text('@rule.md\n')
    (root / store.INDEX_FILE).write_text('# Index\n')

    new = notes.write('memory/a.md', note(), source=SOURCE)
    index = notes.edit(store.INDEX_FILE, '# Index\n', '# Index\n- [A](a.md)\n', source=SOURCE)
    known = notes.edit('memory/a.md', 'body', 'text', source=SOURCE)
    beside = notes.write('global/new.md', note(), source=SOURCE)
    rule = notes.write('global/rule.md', note(), source=SOURCE)
    rules = notes.edit('global/rules.md', '@rule.md', 'First.\n@rule.md', source=SOURCE)

    assert new.todo is not None
    assert store.INDEX_FILE in new.todo
    assert 'global/rules.md' not in new.todo
    assert beside.todo is not None
    assert 'global/rules.md' in beside.todo
    assert index.todo is not None
    assert f'2 lines and {(root / store.INDEX_FILE).stat().st_size} bytes' in index.todo
    assert (known.todo, rule.todo, rules.todo) == (None, None, None)


@pytest.mark.parametrize(
    ('text', 'over'),
    [
        ('- a line\n' * store.LOADED_LINES, False),
        ('- a line\n' * (store.LOADED_LINES + 1), True),
        ('a' * store.LOADED_BYTES, False),
        ('网' * (store.LOADED_BYTES // 2), True),
    ],
    ids=['every line loaded', 'a line over', 'every byte loaded', 'bytes over'],
)
def test_a_write_of_the_index_says_to_shorten_it_only_where_a_session_would_not_load_it_whole(
    root: Path, notes: store.Store, text: str, over: bool
) -> None:
    (root / 'memory').mkdir()
    (root / store.INDEX_FILE).write_text('# Index\n')

    todo = notes.write(store.INDEX_FILE, text, source=SOURCE, expected_hash=digest(root / store.INDEX_FILE)).todo

    assert todo is not None
    assert f'{len(text.encode())} bytes' in todo
    assert (store.ENTRY in todo) is over


def test_a_long_name_and_description_are_cut_in_a_listing_and_searched_whole(root: Path, notes: store.Store) -> None:
    (root / 'a.md').write_text(note('n' * store.MAX_NAME + 'eedle', 'd' * store.MAX_DESCRIPTION + 'needle'))

    (listed,) = notes.index(ROOM).notes
    (hit,) = notes.search('needle').hits

    assert listed.name == hit.name == 'n' * store.MAX_NAME + store.CUT
    assert listed.description == hit.description == 'd' * store.MAX_DESCRIPTION + store.CUT


def test_what_cannot_be_opened_hides_nothing_else(
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch
) -> None:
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

    assert [(each.path, each.name) for each in notes.index(ROOM).notes] == [('a.md', 'a note'), ('closed.md', None)]


def test_a_root_that_cannot_be_opened_is_unavailable(
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.open

    def refuse(path: str | Path, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if path == root:
            raise PermissionError(13, 'Permission denied')
        return real(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, 'open', refuse)

    with pytest.raises(store.Unavailable):
        notes.index(ROOM)


def test_a_note_without_front_matter_and_a_conflict_copy_are_read(root: Path, notes: store.Store) -> None:
    for path in ('bare.md', 'a.sync-conflict-20261224-101010-ABCDEFG.md'):
        (root / path).write_text('No front matter.\n')
        assert notes.read(path).content == 'No front matter.\n'


def test_a_note_that_cannot_be_handed_over_as_it_is_is_not_read(root: Path, notes: store.Store) -> None:
    (root / 'latin.md').write_bytes(b'caf\xe9\n')
    (root / 'large.md').write_text('a' * (store.MAX_BYTES + 1))

    for path in ('latin.md', 'large.md', 'missing.md', 'missing/a.md'):
        with pytest.raises(store.Refused):
            notes.read(path)


# The rules


def test_each_import_of_the_rules_gives_way_to_the_file_it_names(root: Path) -> None:
    (root / 'global').mkdir()
    (root / 'global' / 'rules.md').write_text('First.\n@one.md\nSee @one.md, and mail a@one.md.\n@../two.md\r\nLast.')
    (root / 'global' / 'one.md').write_text(note(body='@three.md'))
    (root / 'two.md').write_text('Two \\1.\n')
    (root / 'global' / 'three.md').write_text('Three.\n')

    rules = store_of(root, 'global/rules.md').rules(10_000)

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
    root: Path, monkeypatch: pytest.MonkeyPatch, written: str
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

    rules = store_of(root, 'global/rules.md').rules(10_000)

    assert rules.text == f'taken.md\n@{written}\nlast.md\n'
    assert rules.files == ['global/rules.md', 'global/taken.md', 'global/last.md']
    assert [each.path for each in rules.left] == [written]


def test_rules_that_are_not_there_are_refused(notes: store.Store) -> None:
    with pytest.raises(store.Refused):
        notes.rules(10_000)


def test_the_rules_take_the_imports_there_is_room_for(root: Path, notes: store.Store) -> None:
    (root / 'rules.md').write_text('@large.md\n@small.md\n')
    (root / 'large.md').write_text('a' * 1000)
    (root / 'small.md').write_text('Small.\n')

    rules = notes.rules(1000)

    assert rules.text == '@large.md\nSmall.\n'
    assert [each.path for each in rules.left] == ['large.md']


def test_a_rules_file_that_is_over_the_room_by_itself_is_cut(root: Path, notes: store.Store) -> None:
    (root / 'rules.md').write_text('a' * 1000 + '"' * 1000)

    text = notes.rules(1500).text

    assert store.weight(text) <= 1500
    assert text.startswith('a' * 900)
    assert text.endswith(store.CUT)


def test_a_search_answers_the_notes_that_hold_every_word_best_first(root: Path, notes: store.Store) -> None:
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


def test_a_search_finds_a_word_written_without_spaces_around_it(root: Path, notes: store.Store) -> None:
    (root / 'a.md').write_text(note('a', 'b', '隧道通向网关。'))

    assert [hit.line for hit in notes.search('网关').hits] == ['隧道通向网关。']


def test_a_line_longer_than_a_search_shows_is_cut_around_the_word(root: Path, notes: store.Store) -> None:
    (root / 'a.md').write_text(note('a', 'b', f'{"x" * 5000} needle {"y" * 5000}'))

    (hit,) = notes.search('needle').hits

    assert hit.line is not None
    assert 'needle' in hit.line
    assert len(hit.line) < 500


def test_a_search_says_how_many_notes_it_leaves_out(root: Path, notes: store.Store) -> None:
    for number in range(store.MAX_HITS + 3):
        (root / f'{number}.md').write_text(note(body='needle'))

    found = notes.search('needle')

    assert (len(found.hits), found.omitted) == (store.MAX_HITS, 3)


@pytest.mark.parametrize('query', ['', ' \n', 'a ' * store.MAX_QUERY], ids=['empty', 'of space', 'too long'])
def test_a_search_without_a_word_or_too_long_is_refused(notes: store.Store, query: str) -> None:
    with pytest.raises(store.Refused):
        notes.search(query)


def test_a_note_replaced_or_taken_away_by_another_program_is_seen_at_the_next_call(
    root: Path, notes: store.Store
) -> None:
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
    assert [each.path for each in notes.index(ROOM).notes] == ['a.md']


def test_a_note_written_in_place_is_seen_by_its_change_time_alone(
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write falls in a later tick of the filesystem's clock than the reading before it, which the case moves itself."""
    clock = FileSystemClock()
    version = store._version  # pyright: ignore[reportPrivateUsage]

    def stamped(status: os.stat_result) -> object:
        return version(clock.read(status))

    monkeypatch.setattr(store, '_version', stamped)
    path = root / 'a.md'
    path.write_text(note(body='needle'))
    assert len(notes.search('needle').hits) == 1

    before = path.stat()
    path.write_text(note(body='thread'))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    clock.now += 1
    clock.mark(after)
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
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch, replacing: bool
) -> None:
    known = notes.write('a.md', note(), source=SOURCE).hash if replacing else None
    before = tree(root)

    def fail(_descriptor: int) -> None:
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(os, 'fsync', fail)
    with pytest.raises(store.Unavailable):
        notes.write('a.md', note(body='Another.'), source=SOURCE, expected_hash=known)

    assert tree(root) == before


def test_a_write_in_progress_shows_in_no_index_and_no_search(
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = notes.write('a.md', note(), source=SOURCE).hash
    before = digest(root / 'a.md')

    with ThreadPoolExecutor(1) as threads, stopped(monkeypatch, 'fsync') as entered:
        writing = threads.submit(notes.write, 'a.md', note(body='needle'), source=SOURCE, expected_hash=known)
        entered.wait()

        assert len(tree(root)) == 2
        assert [each.path for each in notes.index(ROOM).notes] == ['a.md']
        assert notes.search('needle').hits == []
        assert digest(root / 'a.md') == before

    assert writing.result().hash == digest(root / 'a.md')


#: Every change of the note `a.md`, given the store and the hash of the note as its caller read it.
CHANGES: dict[str, Callable[[store.Store, str], object]] = {
    'write': lambda notes, known: notes.write('a.md', note(body='Mine.'), source=SOURCE, expected_hash=known),
    'edit': lambda notes, _known: notes.edit('a.md', 'First.', 'Mine.', source=SOURCE),
    'delete': lambda notes, known: notes.delete('a.md', known),
}


@pytest.mark.parametrize(
    ('change', 'call'), [('write', 'fsync'), ('edit', 'fsync'), ('delete', 'scandir'), ('create', 'fsync')]
)
def test_a_change_whose_deadline_passes_before_it_is_made_is_never_made(
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch, change: str, call: str
) -> None:
    known = notes.write('a.md', note(body='First.'), source=SOURCE).hash
    before = tree(root)
    clock = Clock()
    monkeypatch.setattr(store, 'time', clock)

    with ThreadPoolExecutor(1) as threads:
        with stopped(monkeypatch, call) as entered:
            if change == 'create':
                changing = threads.submit(notes.write, 'b.md', note(), source=SOURCE)
            else:
                changing = threads.submit(CHANGES[change], notes, known)
            entered.wait()
            clock.now = notes.deadline
        with pytest.raises(store.Unavailable):
            changing.result()

    assert tree(root) == before


@pytest.mark.parametrize('change', list(CHANGES))
def test_a_change_that_compared_holds_off_every_other(
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    known = notes.write('a.md', note(body='First. Second.'), source=SOURCE).hash
    clock = Clock()
    monkeypatch.setattr(store, 'time', clock)
    walk = os.scandir

    def last_moment(directory: int) -> object:
        # So the other change waits for the first for the last instant of its time, and not for all of it.
        clock.now = notes.deadline - 0.001
        return walk(directory)

    with ThreadPoolExecutor(1) as threads, stopped(monkeypatch, 'rename', first_only=True) as entered:
        first = threads.submit(notes.edit, 'a.md', 'Second.', 'Edited.', source=SOURCE)
        entered.wait()
        # The first change has compared and not renamed.
        monkeypatch.setattr(os, 'scandir', last_moment)
        with pytest.raises(store.Unavailable):
            CHANGES[change](notes, known)

    assert first.result().hash == digest(root / 'a.md')
    assert notes.read('a.md').content == note(body='First. Edited.', extra=f'source: "{SOURCE}"\n')


def changed_by_another_program(root: Path, body: str) -> None:
    (root / '.incoming').write_text(note(body=body))
    (root / '.incoming').replace(root / 'a.md')


@pytest.mark.parametrize(
    ('change', 'call'),
    [(change, call) for change in ('write', 'edit') for call in ('scandir', 'fsync', 'chmod')]
    + [('delete', 'scandir')],
)
def test_what_another_program_puts_in_place_while_a_change_is_prepared_is_kept(
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch, change: str, call: str
) -> None:
    """Only a read of the note and its rename or removal are left for another program to fall between."""
    (root / 'a.md').write_text(note(body='First.'))
    # Of a mode that a replacement has to be given.
    (root / 'a.md').chmod(0o600)
    known = digest(root / 'a.md')
    real = getattr(os, call)
    changed = threading.Event()

    def meanwhile(*arguments: object, **keywords: object) -> object:
        if not changed.is_set():
            changed.set()
            changed_by_another_program(root, 'First. Theirs.')
        return real(*arguments, **keywords)

    with monkeypatch.context() as patch:
        patch.setattr(os, call, meanwhile)
        if change == 'edit':
            CHANGES[change](notes, known)
        else:
            with pytest.raises(store.Refused):
                CHANGES[change](notes, known)

    assert changed.is_set()
    assert ('Mine. Theirs.' if change == 'edit' else 'First. Theirs.') in (root / 'a.md').read_text()
    assert set(tree(root)) == {'a.md'}


def test_an_edit_of_a_note_that_never_stops_changing_ends_at_its_deadline(
    root: Path, notes: store.Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed_by_another_program(root, 'First.')
    clock = Clock()
    monkeypatch.setattr(store, 'time', clock)
    flush = os.fsync

    def meanwhile(descriptor: int) -> None:
        flush(descriptor)
        clock.now += notes.deadline / 3
        changed_by_another_program(root, f'First. {clock.now}')

    monkeypatch.setattr(os, 'fsync', meanwhile)

    with pytest.raises(store.Unavailable):
        notes.edit('a.md', 'First.', 'Mine.', source=SOURCE)

    assert tree(root) == {'a.md': note(body=f'First. {clock.now}').encode()}


def test_a_directory_that_does_not_answer_is_unavailable_and_available_again_when_it_does(
    notes: store.Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    with stopped(monkeypatch, 'statvfs'):
        notes.deadline = 0.1
        with pytest.raises(store.Unavailable):
            notes.check()

    notes.deadline = 3600
    notes.check()


def test_a_call_past_those_in_hand_is_answered_at_once(notes: store.Store, monkeypatch: pytest.MonkeyPatch) -> None:
    with stopped(monkeypatch, 'statvfs'):
        notes.deadline = 0.05
        for _ in range(store.MAX_CALLS):
            with pytest.raises(store.Unavailable):
                notes.check()

        # One that waited in line would wait past the case's own bound.
        notes.deadline = 3600
        with pytest.raises(store.Unavailable):
            notes.check()


def test_a_directory_that_is_not_there_is_unavailable(tmp_path: Path) -> None:
    missing = store_of(tmp_path / 'missing')

    for call in (missing.check, lambda: missing.index(ROOM)):
        with pytest.raises(store.Unavailable):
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
