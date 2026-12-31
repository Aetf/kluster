"""The `qBittorrent` dashboard: the server's log, out of the log store.

Two panels, one above the other: the lines the server marks as a warning or
worse, and every line it writes, the newest first. One field above them holds
a text to look for, a torrent's name or a part of it, in either case of its
letters, and both panels show the lines that hold it. With nothing in it they
show every line. The dashboard reaches as far back as the store does
(declarative/cluster-infra.md §1 item 6).

**A line carries its level in its first characters**: the server writes `(N)`,
`(I)`, `(W)` or `(C)`, the time, and the message, and translates the message
alone (`FileLogger::addLogMessage`, `src/app/filelogger.cpp` at release 5.3.2).

**What stands in it is what the container writes to its output**, since that
is what the store holds. The server keeps its log in a file of its profile,
and writes to its output a few lines alone, the address of its page at each
start and that it ends at each stop. So the panel of every line holds those,
and that of the warnings none.
"""

from __future__ import annotations

from typing import Any

from kluster.lib.monitoring.grafana import LOGS_DATASOURCE, LOGS_DATASOURCE_TYPE

__all__ = (
    'CONFIGMAP',
    'FILE',
    'SEARCH_VARIABLE',
    'TITLE',
    'UID',
    'model',
)

#: The dashboard's title and its identifier in Grafana.
TITLE = 'qBittorrent'
UID = 'qbittorrent'

#: The `ConfigMap` holding it, and its file there.
CONFIGMAP = 'dashboard-qbittorrent'
FILE = 'qbittorrent.json'

#: The variable that holds the text to look for.
SEARCH_VARIABLE = 'search'

#: The first characters of a line at warning or worse, as an expression.
_WARNINGS = r'^\((W|C)\) '

#: How many lines a panel fetches, the newest.
_LINES = 1000

#: A panel's width on Grafana's grid, the whole of it.
_WIDTH = 24

_SOURCE = {'type': LOGS_DATASOURCE_TYPE, 'uid': LOGS_DATASOURCE}


def _query(namespace: str, container: str, *filters: str) -> str:
    """The lines of `container`, in the pods of `namespace`, that hold the searched text and pass each of `filters`, an expression each.

    An expression stands between backquotes, which LogsQL reads as they are,
    so a backslash in it needs no second. Grafana escapes the searched text
    for an expression, so a bracket in a torrent's name is that bracket.
    """
    stream = f'{{kubernetes.pod_namespace="{namespace}",kubernetes.container_name="{container}"}}'
    return ' '.join((stream, *(f'~`{it}`' for it in (*filters, f'(?i)${{{SEARCH_VARIABLE}:regex}}'))))


def _panel(panel_id: int, title: str, description: str, *, y: int, height: int, expr: str) -> dict[str, Any]:
    return {
        'id': panel_id,
        'type': 'logs',
        'title': title,
        'description': description,
        'datasource': _SOURCE,
        'gridPos': {'h': height, 'w': _WIDTH, 'x': 0, 'y': y},
        'options': {'showTime': True, 'wrapLogMessage': True, 'enableLogDetails': True, 'sortOrder': 'Descending'},
        'targets': [
            {
                'refId': 'A',
                'datasource': _SOURCE,
                'editorMode': 'code',
                'queryType': 'instant',
                'expr': expr,
                'maxLines': _LINES,
                'direction': 'desc',
            }
        ],
    }


def model(*, namespace: str, container: str) -> dict[str, Any]:
    """The dashboard of the server that runs as `container` in the pods of `namespace`."""
    warnings, every = 9, 18
    return {
        'uid': UID,
        'title': TITLE,
        'editable': True,
        'schemaVersion': 39,
        'time': {'from': 'now-24h', 'to': 'now'},
        'refresh': '1m',
        'templating': {
            'list': [
                {
                    'name': SEARCH_VARIABLE,
                    'label': 'Search',
                    'type': 'textbox',
                    'query': '',
                    'current': {'text': '', 'value': ''},
                    'options': [{'selected': True, 'text': '', 'value': ''}],
                    'hide': 0,
                }
            ]
        },
        'panels': [
            _panel(
                1,
                'Warnings and errors',
                'The lines the server marks (W), a warning, or (C), critical. None while its log is in its own files.',
                y=0,
                height=warnings,
                expr=_query(namespace, container, _WARNINGS),
            ),
            _panel(
                2,
                'Every line',
                f'The newest {_LINES}: each torrent added, finished and removed among them, once the server writes its '
                'log to its output. Until then, a few lines at each start and stop.',
                y=warnings,
                height=every,
                expr=_query(namespace, container),
            ),
        ],
    }
