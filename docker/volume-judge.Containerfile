# vim: set ft=Dockerfile
#
# The runtime of a backed claim's spot-restore judge: an interpreter that opens
# each embedded database restored from the claim's copies with the engine's
# own check. It carries no code of this repository; the judge is a program of
# this repository's on the standard library alone, which the drill supplies at
# run time, so the interpreter is on the line `.python-version` names, held
# there by a renovate bound that moves with that line (framework/ci.md §4).
#
# The base is Debian's, a release named in its tag: that release's SQLite is
# the one Python's `sqlite3` module is built against, and so the SQLite every
# copy is judged with. The release moves by hand, in the tag here and in the
# conf's `TAG` together.
FROM docker.io/library/python:3.12-slim-trixie@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

# The user the build checks as, which is no user the pod needs: the judge runs
# as its claim's workload, whatever user that is, and nothing here is owned by
# or written for one. The build reads the base's Debian release back against
# the conf's, and opens a database through `sqlite3` and checks it, printing
# the SQLite it judges with, so an image whose interpreter or SQLite does not
# start, or whose base is of another release than its tag names, is never
# published.
ARG DEBIAN_RELEASE
USER 65534:65534
RUN set -eu; \
    . /etc/os-release; \
    test "${ID}" = debian; \
    test "${VERSION_ID}" = "${DEBIAN_RELEASE}"; \
    python3 -c "import sqlite3; c = sqlite3.connect(':memory:'); assert c.execute('PRAGMA integrity_check').fetchall() == [('ok',)]; print('sqlite_version', sqlite3.sqlite_version)"
