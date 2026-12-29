"""ZeroTier's vendored rule compiler, run in-process through QuickJS (`quickjs-ng`).

Loads `tests/vendor/zerotier-rule-compiler/rule-compiler.js` and invokes its
`exports.compile(program, rules, caps, tags)` inside a fresh bounded
`quickjs.Context`, with no subprocess and no network access. Returns
`CompiledRules` when the compiler accepts `program`, or raises `CompileError`
carrying the compiler's `(line, column, message)` when it refuses.
"""

# `quickjs-ng` ships no type stubs (`_quickjs` is an untyped C extension), so
# its `Context` and return values are unknown to the checker.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import quickjs

#: The vendored ZeroTier rule compiler and its provenance record.
VENDOR = Path(__file__).parent / 'vendor' / 'zerotier-rule-compiler'
SOURCE = VENDOR / 'source.toml'
COMPILER = VENDOR / 'rule-compiler.js'

#: Bounds on a single compilation: CPU time in seconds (well above the few
#: milliseconds a compile takes, and below pytest's per-case bound) and heap
#: memory in bytes.
TIME_LIMIT_SECONDS = 20
MEMORY_LIMIT_BYTES = 64 * 1024 * 1024

#: Minimal CommonJS and console globals `rule-compiler.js` expects: `exports`
#: receives `compile`, and the catch block in `compile` logs `e.stack`.
_GLOBALS_SHIM = 'var exports = {}; var console = { log: function() {} };'

#: Wrapper that runs `exports.compile` over the injected `__program` string and
#: serializes its error or output structures back as JSON.
_COMPILE_CALL = """
(function() {
    var rules = [];
    var caps = {};
    var tags = {};
    var err = exports.compile(__program, rules, caps, tags);
    return JSON.stringify({ err: err, rules: rules, caps: caps, tags: tags });
})()
"""


class CompileError(Exception):
    """Refusal reported by ZeroTier's rule compiler, preserving its source location."""

    line: int
    column: int
    message: str

    def __init__(self, line: int, column: int, message: str) -> None:
        self.line = line
        self.column = column
        self.message = message
        super().__init__(f'line {line} column {column}: {message}')


@dataclass(frozen=True)
class CompiledRules:
    """The low-level rules, capabilities, and tags accepted by ZeroTier's rule compiler."""

    rules: tuple[dict[str, Any], ...]
    capabilities: dict[str, Any]
    tags: dict[str, Any]


def compile_rules(program: str) -> CompiledRules:
    """Compile `program` with ZeroTier's vendored `rule-compiler.js` as Central compiles a `rulesSource`."""
    context = quickjs.Context()
    context.set_time_limit(TIME_LIMIT_SECONDS)
    context.set_memory_limit(MEMORY_LIMIT_BYTES)
    context.eval(_GLOBALS_SHIM)
    context.eval(COMPILER.read_text(encoding='utf-8'))
    context.set('__program', program)
    raw = cast('object', context.eval(_COMPILE_CALL))
    if not isinstance(raw, str):
        raise TypeError(f'rule compiler returned {type(raw).__name__}, expected JSON string')

    payload = cast('dict[str, Any]', json.loads(raw))
    error = payload['err']
    if error is not None:
        line, column, message = cast('tuple[int, int, str]', tuple(error))
        raise CompileError(int(line), int(column), str(message))

    return CompiledRules(
        rules=tuple(cast('list[dict[str, Any]]', payload['rules'])),
        capabilities=cast('dict[str, Any]', payload['caps']),
        tags=cast('dict[str, Any]', payload['tags']),
    )
