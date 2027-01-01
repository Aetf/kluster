"""Torrents made for a case, as the torrent server holds them: on disk, in its profile, and in the state the case gives each.

A server that starts on a profile takes each torrent's state from its resume
data, so what a case is about, how long ago a torrent finished, what it has
uploaded and which tags it carries, is written there, and nobody waits or
uploads. The keys are libtorrent's and qBittorrent's own
(`src/base/bittorrent/bencoderesumedatastorage.cpp` at release 5.3.2).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

__all__ = ('Made', 'profile_files')

_DAY = 86400
_PIECE = 16384


@dataclass(frozen=True, kw_only=True)
class Made:
    """One torrent of one file, and the state the server holds it in."""

    name: str
    """Its name, which is its file's."""
    category: str = ''
    tags: tuple[str, ...] = ()
    tracker: str = 'announce.elsewhere.example'
    """The host it announces at."""
    ratio: float = 0.0
    finished_days: float = 10
    """How long ago it finished, and for how long it has seeded since."""
    linked: bool = False
    """Whether a file outside the seeding tree is a hard link to its own."""
    complete: bool = True
    note: str = ''
    """What sets it apart from another torrent of the same name, as a tracker's own mark does."""

    @property
    def content(self) -> bytes:
        return (self.name.encode() + b'\n') * 200

    @property
    def _info(self) -> dict[str, object]:
        content = self.content
        pieces = [content[at : at + _PIECE] for at in range(0, len(content), _PIECE)]
        return {
            'length': len(content),
            'name': self.name,
            'piece length': _PIECE,
            'pieces': b''.join(hashlib.sha1(it).digest() for it in pieces),
            'source': self.note,
        }

    @property
    def hash(self) -> str:
        """Its identifier, by which the server's API and every reader of it name it."""
        return hashlib.sha1(_bencoded(self._info)).hexdigest()

    def _state(self, folder: str) -> Mapping[str, object]:
        now = int(time.time())  # noqa: TID251 -- the servers that read the torrent tell its age by their own clocks
        size = len(self.content)
        finished = now - int(self.finished_days * _DAY)
        pieces = -(-size // _PIECE)
        return {
            'file-format': 'libtorrent resume file',
            'file-version': 1,
            'info-hash': bytes.fromhex(self.hash),
            'save_path': folder,
            'pieces': (b'\x01' if self.complete else b'\x00') * pieces,
            'added_time': finished - 60,
            'completed_time': finished if self.complete else 0,
            'total_downloaded': size if self.complete else 0,
            'total_uploaded': int(size * self.ratio),
            'active_time': now - finished,
            'finished_time': now - finished,
            'seeding_time': now - finished,
            'trackers': [[f'http://{self.tracker}/announce']],
            'qBt-category': self.category,
            'qBt-name': '',
            'qBt-savePath': folder,
            'qBt-tags': list(self.tags),
            'qBt-seedStatus': int(self.complete),
            'qBt-contentLayout': 'Original',
        }

    def profile(self, folder: str) -> Mapping[str, bytes]:
        """The two files the server keeps of it, by their names, with its content in `folder`."""
        torrent = {'announce': f'http://{self.tracker}/announce', 'info': self._info}
        return {
            f'{self.hash}.torrent': _bencoded(torrent),
            f'{self.hash}.fastresume': _bencoded(self._state(folder)),
        }


def _bencoded(value: object) -> bytes:
    match value:
        case int():
            return b'i%de' % value
        case bytes():
            return b'%d:%s' % (len(value), value)
        case str():
            return _bencoded(value.encode())
        case list():
            return b'l' + b''.join(_bencoded(it) for it in cast('list[object]', value)) + b'e'
        case dict():
            keyed = sorted((key.encode(), held) for key, held in cast('dict[str, object]', value).items())
            return b'd' + b''.join(_bencoded(key) + _bencoded(held) for key, held in keyed) + b'e'
        case _:
            raise AssertionError(f'{value!r} is nothing a torrent holds')


def profile_files(made: Iterable[Made], *, tree: Path, library: Path, folder: str) -> dict[str, bytes]:
    """Lays the content of each torrent into `tree`, and what links to it into `library`; what the server's profile holds of them, by path under its `qBittorrent`.

    `folder` is where the server sees `tree`.
    """
    held: dict[str, bytes] = {}
    categories: dict[str, object] = {}
    for it in made:
        file = tree / it.name
        if it.complete:
            _ = file.write_bytes(it.content)
        if it.linked:
            os.link(file, library / it.name)
        categories |= {it.category: {'save_path': ''}} if it.category else {}
        held |= {f'data/BT_backup/{name}': content for name, content in it.profile(folder).items()}
    return held | {'config/categories.json': json.dumps(categories).encode()}
