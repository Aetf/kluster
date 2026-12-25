"""A minted credential and the retirement it still owes.

The contract is here. The property it keeps belongs to the register --
`docs/credentials.md` §4, under the shape every minting subcommand has -- and
why a platform's retirement runs as the credential it does belongs to that
platform's module, which is what builds the closure.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated

from kluster.lib.secret import Secret


@dataclass(frozen=True)
class Delivery[T]:
    """A credential live at its provider, with what it supersedes not yet retired.

    Both fields are private, so a row that reaches for the credential directly
    is a type error rather than a working shortcut, and `deliver` is what
    spends one. That is the half this type enforces. What is left is the
    callables the value is handed to -- `deliver`'s `push` and `about`'s
    `describe` -- and of those only `deliver` pushes before it retires: a
    `describe` that keeps the value instead of returning a description of it
    defeats the order exactly as a public field would. Python cannot constrain
    what a caller's function does with its argument, so that much stays a
    convention to look for in review. So does where the mint is called: one
    made ahead of `deliver` and handed to it as `lambda: pending` has asked its
    platform already.

    The retirement is a closure the mint built rather than a call the caller
    makes, because which credential may run it is the mint's knowledge.
    """

    #: Out of the repr and out of comparison as well as private: a delivery
    #: printed in a log line, or compared in a failed assertion -- which prints
    #: the fields that took part in the comparison -- would otherwise print the
    #: credential it carries.
    _credential: Annotated[T, Secret] = field(repr=False, compare=False)
    _retire: Callable[[], None]

    @staticmethod
    def of[U](credential: U, retire: Callable[[], None]) -> Delivery[U]:
        """What a mint returns: what it created, and how to retire what that replaces.

        A static method with a parameter of its own rather than a classmethod,
        because a classmethod cannot solve the class's parameter from what it
        is handed and would answer `Delivery[Unknown]` at every mint.
        """
        return Delivery(_credential=credential, _retire=retire)

    def about[U](self, describe: Callable[[T], U]) -> Delivery[U]:
        """The same pending retirement, around a fuller description of the same credential.

        For a mint layered on another: the outer one knows things the inner
        call could not report, and neither may take the value out to say so.
        """
        return Delivery(_credential=describe(self._credential), _retire=self._retire)

    @staticmethod
    def deliver[U, R](
        *, open_slot: Callable[[], object], mint: Callable[[], Delivery[U]], push: Callable[[U], R]
    ) -> tuple[U, R]:
        """Open the slot, mint the credential, push it into the slot, and only then retire what it supersedes.

        The one way to a minted credential, so the order is this function's and
        not each row's. `open_slot` comes first because a slot that turns out not
        to open -- a kit whose password was mistyped, a stack this machine has no
        passphrase for -- costs nothing while no platform has been asked for
        anything; met at the push it leaves a credential live at its provider and
        held by nobody. So `open_slot` refuses what can be known of the slot
        without writing it, and everything that asks a platform, the seed's own
        authorization included, belongs in `mint`.

        Answers with the credential and with whatever `push` returned, because
        a caller may need either and this is where both become reachable.
        """
        _ = open_slot()
        pending = mint()
        credential = pending._credential
        pushed = push(credential)
        pending._retire()
        return credential, pushed
