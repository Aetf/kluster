"""ZeroTier's own rule compiler accepts the overlay's rendered flow rules.

The program reaches ZeroTier Central as the network's `rulesSource`, and Central
compiles it during `up`: a program it refuses is a failed live `up`, for the
physical stack inside a cutover window at worst. `test_flow_rules` holds what
the rules mean; this holds that they are rules at all, in the language as the
release the CI member runs compiles it.

The compiler is ZeroTier's `rule-compiler.js`, vendored under
`tests/vendor/zerotier-rule-compiler/` at that release -- `source.toml` there
records which, and how to take it again -- and executed in-process through
`flow_rules_compiler` (`quickjs-ng`). Nothing here reaches the network.

The program is rendered in both shapes it is handed addresses in: the suite's
literals (`overlay_flow_rules`), and the physical stack's own inputs, read
from `conventions` as the stack reads them. The node addresses it is rendered
over are made-up ten-hex-digit ones either way, since the real ones are minted
in state.
"""

from __future__ import annotations

import hashlib
import tomllib
from collections.abc import Callable
from typing import cast

import flow_rules_compiler
import pytest
from overlay_flow_rules import NODE_IDS, rules

from kluster import conventions
from kluster.components.overlay.flow_rules import flow_rules


def stack_program() -> str:
    """The program over the addresses the physical stack hands `flow_rules`."""
    return flow_rules(
        gateway_overlay_address=conventions.overlay.UDM,
        homelab_overlay_address=conventions.overlay.member(conventions.overlay.MEMBER_HOMELAB).address,
        resolver_site_addresses=[service.address for service in conventions.gateway.RESOLVERS],
    ).render(NODE_IDS)


@pytest.mark.parametrize('program', [rules, stack_program], ids=['literals', 'stack'])
def test_zerotier_compiles_the_rendered_flow_rules(program: Callable[[], str]) -> None:
    compiled = flow_rules_compiler.compile_rules(program())

    # Not vacuous: the program compiled to rules, not to an empty network.
    assert compiled.rules


def test_a_program_zerotier_refuses_fails_by_line() -> None:
    """The control: the harness reads the compiler's refusal, so a green case above is a compiled program."""
    broken = rules().replace('accept;', 'acept;')
    assert broken != rules()
    bad_line = next(number for number, line in enumerate(broken.splitlines(), start=1) if 'acept;' in line)

    with pytest.raises(flow_rules_compiler.CompileError) as raised:
        _ = flow_rules_compiler.compile_rules(broken)

    assert raised.value.line == bad_line
    assert raised.value.column > 0
    assert raised.value.message
    assert f'line {bad_line}' in str(raised.value)


def test_the_vendored_compiler_is_the_copy_its_record_names() -> None:
    """A copy edited by hand, or taken from another tag without its record, fails by name."""
    source = tomllib.loads(flow_rules_compiler.SOURCE.read_text())
    recorded = cast('dict[str, str]', source['sha256'])
    on_disk = {
        path.name for path in flow_rules_compiler.VENDOR.iterdir() if path.name != flow_rules_compiler.SOURCE.name
    }

    assert set(recorded) == on_disk
    for name, digest in recorded.items():
        assert hashlib.sha256((flow_rules_compiler.VENDOR / name).read_bytes()).hexdigest() == digest, name
