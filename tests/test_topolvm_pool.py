"""The program that builds a node's thin pool, run whole against a stand-in node: what it writes, and what it says.

`components/topolvm/shell/thin-pool.sh` is the one thing in the repository
that writes to a node's disk on its own, so every state a partition can be in
is a case here, and what each case holds is which commands that write ran. The
program runs under the dash `mise.toml` pins, a release of the one in
TopoLVM's image.

Its commands that need a device are stand-ins: `nsenter`, which is the node's
LVM behind it; `stat` and `blockdev`. So is `sleep`. Each exits as the real one
does, LVM's at 2.03.39. The partition is a file behind a link, which the real
`cmp` judges, but for a place the case has fail to read, and the lock is the
real `flock`'s.

**No case waits.** The program waits only through `sleep`, and the stand-in
returns at once: it applies the next change the case has for the node, or,
where there is none, ends the program, as the kubelet would. So a run is as
many passes as the case has changes, and one more.
"""

from __future__ import annotations

import os
import shutil
import signal
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import pinned_tools
import process_sessions
import pytest

from kluster.components.topolvm import thin_pool_script

#: A stop-loss on one run, which takes milliseconds.
BOUND = 30

GROUP = 'local'
POOL = 'pool'

#: A 30 GiB partition's extents.
EXTENTS = 7679

MIB = 1024**2

#: The partition's size, and where its last 1 MiB begins.
SIZE = 8 * MIB
LAST = SIZE - MIB

#: LVM's answers on the partition, as `pvs -o pv_fmt,vg_name` prints them.
OURS = f'  lvm2 {GROUP}'
ANOTHERS = '  lvm2 backups'
NO_GROUP = '  lvm2'

#: What `vgcreate` and `lvcreate` take to answer their own question.
ANSWERS_ITSELF = '--yes|-y*|--force|-f*|--wipesignatures|-W*|--zero=y'

#: The node's LVM, behind the `nsenter` the program reaches it by. The
#: partition is the device 252:33. `vgcreate` finds a signature further in
#: where the case has one, and asks: an answer it is handed wipes it, and none
#: is a refusal, with status 5, LVM's for every failure. Where the case has it
#: hang, the first one does.
NSENTER = f"""#!/bin/sh
while [ "$1" != /sbin/lvm ]; do shift; done
shift
verb=$1
case $verb in pvs | lvs | vgs) ;; *) echo "$*" >>"$NODE/wrote" ;; esac
if [ -e "$NODE/$verb.fails" ]; then
	echo "  $verb: failed" >&2
	exit 5
fi
case $verb in
pvs) case "$*" in *'pv_major=252 && pv_minor=33'*) cat "$NODE/pv" ;; esac ;;
lvs) cat "$NODE/pool" ;;
vgs) echo "  $(cat "$NODE/extents")" ;;
vgcreate)
	[ ! -e "$NODE/vgcreate.hangs" ] || ! mkdir "$NODE/hung" 2>/dev/null || {{ echo running >"$NODE/vgcreate.hangs"; read -r _ <"$NODE/vgcreate.ends"; }}
	if [ -e "$NODE/missed" ]; then
		answer=
		for word in "$@"; do case $word in {ANSWERS_ITSELF}) answer=y ;; esac; done
		[ -n "$answer" ] || read -r answer || answer=n
		[ "$answer" = y ] || exit 5
	fi
	echo '{OURS}' >"$NODE/pv"
	;;
lvcreate) echo '  thin-pool' >"$NODE/pool" ;;
esac
"""

#: The real `cmp`, but where the case has the read that begins at an offset
#: fail, which it exits 2 on.
CMP = """#!/bin/sh
case " $* " in *" --ignore-initial=$(cat "$NODE/unreadable"):0 "*)
	echo "cmp: Input/output error" >&2
	exit 2
	;;
esac
exec "$CMP" "$@"
"""

BLOCKDEV = """#!/bin/sh
[ ! -e "$NODE/blockdev.fails" ] || exit 1
[ ! -e "$NODE/blockdev.says" ] || exec cat "$NODE/blockdev.says"
wc -c <"$2"
"""

#: 252:33 is the partition's number and no other file's. Where the case has a
#: second partition of the label, the link names that one from here on.
STAT = """#!/bin/sh
case $3 in "$NODE/vda6") echo 'fc 21' ;; *) echo 'fc 31' ;; esac
[ ! -e "$NODE/vdb6" ] || ln -sf "$NODE/vdb6" "$PARTITION"
"""

#: The program's waits. A change is a script of the case's, applied once.
SLEEP = """#!/bin/sh
for change in "$NODE"/changes/*; do
	[ -e "$change" ] || break
	. "$change"
	rm "$change"
	exit 0
done
kill -TERM "$PPID"
"""


@dataclass
class Node:
    """The stand-in node, and what the program did to it."""

    root: Path
    device: Path = field(init=False)
    partition: Path = field(init=False)

    def __post_init__(self) -> None:
        self.device = self.root / 'vda6'
        with self.device.open('wb') as device:
            _ = device.truncate(SIZE)
        self.partition = self.root / 'r-local'
        self.partition.symlink_to(self.device)
        (self.root / 'changes').mkdir()
        self.set(pv='', pool='', unreadable='', extents=str(EXTENTS), wrote='')
        tools = self.root / 'bin'
        tools.mkdir()
        stand_ins = {'nsenter': NSENTER, 'cmp': CMP, 'blockdev': BLOCKDEV, 'stat': STAT, 'sleep': SLEEP}
        for name, text in stand_ins.items():
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)

    def set(self, **state: str) -> None:
        """The node's state, each a file the stand-ins read."""
        for name, text in state.items():
            (self.root / name).write_text(text)

    def write(self, offset: int, on: str = 'vda6') -> None:
        """One byte that is no zero, on the partition."""
        with (self.root / on).open('r+b') as device:
            _ = device.seek(offset)
            _ = device.write(b'\x01')

    def then(self, change: str) -> None:
        """A shell command to run on the node at the program's next wait."""
        changes = self.root / 'changes'
        (changes / str(len(list(changes.iterdir())))).write_text(change)

    @property
    def command(self) -> list[str]:
        return [pinned_tools.located('dash'), '-c', thin_pool_script()]

    @property
    def environment(self) -> dict[str, str]:
        return {
            'PATH': f'{self.root / "bin"}:{os.environ["PATH"]}',
            'NODE': str(self.root),
            'CMP': shutil.which('cmp') or '',
            'PARTITION': str(self.partition),
            'VOLUME_GROUP': GROUP,
            'THIN_POOL': POOL,
            'LOCK': str(self.root / 'lock'),
            'FIRST_PASS': str(self.root / 'first-pass'),
            'RETRY_SECONDS': '30',
        }

    def run(self) -> list[str]:
        """Runs the program until it waits with no change left, and returns its verdicts.

        Whatever they are, it has marked its first pass ended, which the
        driver starts on, and ends cleanly when it is told to.
        """
        ended = process_sessions.run(self.command, env=self.environment, timeout=BOUND, text=True)
        assert ended.returncode == 0, ended.stderr
        assert (self.root / 'first-pass').exists(), ended.stderr
        return ended.stdout.splitlines()

    @property
    def wrote(self) -> list[str]:
        """Each command that writes to the disk, as it was run."""
        return (self.root / 'wrote').read_text().splitlines()

    @property
    def verbs(self) -> list[str]:
        return [command.split()[0] for command in self.wrote]


@pytest.fixture
def node(tmp_path: Path) -> Node:
    """A node whose partition is made and blank."""
    return Node(tmp_path)


def test_a_blank_partition_is_given_the_group_and_then_the_pool(node: Node) -> None:
    (verdict,) = node.run()

    assert verdict.startswith('built: ')
    assert node.verbs == ['vgcreate', 'lvcreate']


@pytest.mark.parametrize(
    ('not_blank', 'says', 'made_on'),
    [
        pytest.param('vdb6', 'built: ', ['vda6'], id='repointed at one that is not blank'),
        pytest.param('vda6', 'refused: ', [], id='repointed at a blank one'),
    ],
)
def test_the_partition_that_is_judged_is_the_one_that_is_written(
    node: Node, not_blank: str, says: str, made_on: list[str]
) -> None:
    """Two partitions can carry the label, and the link can move to the other before the first read.

    The other is the larger one, so its size is no answer about the first.
    """
    (node.root / 'vdb6').write_bytes(bytes(2 * SIZE))
    node.write(0, on=not_blank)

    (verdict,) = node.run()

    assert verdict.startswith(says)
    assert [Path(command.split()[-1]).name for command in node.wrote[:1]] == made_on


def test_a_partition_that_carries_the_group_and_the_pool_is_written_to_by_nothing(node: Node) -> None:
    """The worker's pool disk after a rebuild, and a control plane's partition after its EPHEMERAL is made again."""
    node.set(pv=OURS, pool='  thin-pool')

    (verdict,) = node.run()

    assert verdict.startswith('built: ')
    assert node.wrote == []


def test_a_group_without_its_pool_is_given_the_pool_alone(node: Node) -> None:
    """What a pass cut off between its two commands leaves."""
    node.set(pv=OURS)

    (verdict,) = node.run()

    assert verdict.startswith('built: ')
    assert node.verbs == ['lvcreate']


@pytest.mark.parametrize(
    ('carried', 'named'),
    [
        pytest.param(ANOTHERS, 'backups', id="another group's"),
        pytest.param(NO_GROUP, 'no volume group', id='of no group'),
    ],
)
def test_another_physical_volume_is_refused_by_name_and_left_as_it_is(node: Node, carried: str, named: str) -> None:
    node.set(pv=carried)

    (verdict,) = node.run()

    assert verdict.startswith('refused: ')
    assert named in verdict
    assert node.wrote == []


@pytest.mark.parametrize(
    'offset',
    [
        pytest.param(0, id='the first byte'),
        pytest.param(MIB - 1, id='the last of the first 1 MiB'),
        pytest.param(LAST, id='the first of the last 1 MiB'),
        pytest.param(SIZE - 1, id='the last byte'),
    ],
)
def test_a_partition_written_to_at_either_end_is_refused_and_left_as_it_is(node: Node, offset: int) -> None:
    node.write(offset)

    (verdict,) = node.run()

    assert verdict.startswith('refused: ')
    assert node.wrote == []


def test_a_partition_too_small_to_hold_the_zeros_is_refused(node: Node) -> None:
    """A read that ends too soon is no reading of 1 MiB of zeros."""
    os.truncate(node.device, MIB - 1)

    (verdict,) = node.run()

    assert verdict.startswith('refused: ')
    assert node.wrote == []


@pytest.mark.parametrize(
    'state',
    [
        pytest.param({'blockdev.fails': ''}, id="the reading of the partition's size"),
        pytest.param({'blockdev.says': 'abc'}, id='the shell, on a size that is no number'),
        pytest.param({'unreadable': '0'}, id='the read of its first 1 MiB'),
        pytest.param({'unreadable': str(LAST)}, id='the read of its last 1 MiB'),
        pytest.param({'pvs.fails': ''}, id='the listing of physical volumes'),
        pytest.param({'pv': OURS, 'lvs.fails': ''}, id='the listing of the group'),
        pytest.param({'pv': OURS, 'vgs.fails': ''}, id="the reading of the group's size"),
    ],
)
def test_a_command_that_fails_is_no_answer_and_nothing_is_written(node: Node, state: dict[str, str]) -> None:
    node.set(**state)

    (verdict,) = node.run()

    assert verdict.startswith('failed: ')
    assert node.wrote == []


def test_a_signature_that_lvm_finds_is_never_answered_for(node: Node) -> None:
    """LVM asks before it wipes a signature further in than the zeros, and takes no answer for a refusal."""
    node.set(missed='')

    (verdict,) = node.run()

    assert verdict.startswith('failed: ')
    assert node.verbs == ['vgcreate']
    assert (node.root / 'pv').read_text() == ''


def test_a_partition_made_after_the_pod_started_is_given_its_pool(node: Node) -> None:
    node.partition.unlink()
    node.then('ln -s "$NODE/vda6" "$PARTITION"')

    first, second = node.run()

    assert first.startswith('waiting: ')
    assert second.startswith('built: ')
    assert node.verbs == ['vgcreate', 'lvcreate']


def test_a_pass_that_failed_is_made_again_and_makes_only_what_is_missing(node: Node) -> None:
    node.set(**{'lvcreate.fails': ''})
    node.then('rm "$NODE/lvcreate.fails"')

    first, second = node.run()

    assert first.startswith('failed: ')
    assert second.startswith('built: ')
    assert node.verbs == ['vgcreate', 'lvcreate', 'lvcreate']


def test_a_pass_writes_nothing_while_the_subshell_of_a_killed_one_still_runs(node: Node) -> None:
    """The subshell a pass runs in holds the lock after the program's own shell is gone."""
    running, ends = node.root / 'vgcreate.hangs', node.root / 'vgcreate.ends'
    os.mkfifo(running)
    os.mkfifo(ends)

    with process_sessions.started(
        node.command, env=node.environment, stdout=process_sessions.DEVNULL, stderr=process_sessions.DEVNULL
    ) as predecessor:
        assert running.read_text() == 'running\n'
        os.kill(predecessor.pid, signal.SIGKILL)
        _ = predecessor.wait(timeout=BOUND)

        (verdict,) = node.run()

        assert verdict.startswith('waiting: ')
        assert node.verbs == ['vgcreate']


@pytest.mark.parametrize('extents', [4, 514, 515, 516, 1030, EXTENTS, 53_759, 262_143])
def test_the_pool_fills_its_group_but_for_three_times_a_metadata_that_covers_it(node: Node, extents: int) -> None:
    """The metadata, LVM's spare of it and room for it to grow, each at 128 bytes for every 64 KiB of the pool."""
    node.set(pv=OURS, extents=str(extents))

    _ = node.run()

    (command,) = node.wrote
    words = command.split()
    options = dict(pairwise(words))
    data = int(options['--extents'])
    metadata_mib = int(options['--poolmetadatasize'].removesuffix('m'))
    assert options['--chunksize'] == '64k'
    assert data + 3 * (metadata_mib // 4) == extents
    assert metadata_mib % 4 == 0
    chunks = data * 4 * 1024 // 64
    assert metadata_mib * 1024 * 1024 >= chunks * 128
