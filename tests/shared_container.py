"""What a container that runs several scenarios in turn does between two of them.

A container a scenario has to itself ends its processes with it and takes its
files along. One that several share runs `cleared` ahead of each, so that the
next finds neither. It runs inside the container, under the shell, the `find`
and the `rm` of whatever image that is.
"""

from __future__ import annotations


def cleared(*directories: str) -> str:
    """The shell line that kills every process an earlier scenario left and deletes what the container's user owns in each of `directories`, and ends the run where any of it cannot be deleted.

    A directory is a word of the shell's, so a variable that lists some is one
    too. The kill reaches neither the shell that runs it nor the container's
    first process (kill(2)), and there is often nothing else for it to reach.
    What the image ships in a directory belongs to another user and stays, as
    it does in a container a scenario has to itself. The deletion is `rm`'s,
    whose failure `find` exits with (POSIX, `find`, `-exec` with `+`): the
    `-delete` of busybox's `find` exits 0 where a deletion was refused, and
    the busybox of Authelia's image has none.
    """
    return (
        'kill -KILL -1 2>/dev/null || :; '
        f'find {" ".join(directories)} -mindepth 1 -user "$(id -u)" -prune -exec rm -rf {{}} + || exit'
    )
