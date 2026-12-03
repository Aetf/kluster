"""The guard that keeps the worker's disk when its replacement has no file to be created from.

`SourceGuard` declares the disk's `source` and binds a `before_delete` hook on
the disk that raises `ImageMissing` while no file is at the path this run
declares (declarative/physical.md §3, "Rebuilding the worker"; operations.md
§3.2). What a refusal keeps is the disk: the seed and the domain are deleted
before it, and a plain `up` creates them again on it. It covers a missing
file only; a create that fails for another reason still fails after the
delete.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pulumi

from putils import async_output, resolve

__all__ = ('ImageMissing', 'SourceGuard')


class ImageMissing(RuntimeError):
    """The disk's `before_delete` hook refused: no file is at the path its replacement would be created from.

    `path` is that path as this run declared it, or `None` where the run
    declared none. The refusal names the run that puts the file there.
    """

    def __init__(self, message: str, *, path: str | None) -> None:
        super().__init__(message)
        self.path: str | None = path


@dataclass
class SourceGuard:
    """The disk's `source`, and the hook that refuses to delete the disk when nothing is there.

    One instance per disk and per program run: the path it holds is the one
    this run declared. The hook runs only on a step of the disk, which begins
    once the disk registers, and that waits on `source`; so whenever the hook
    runs, the guard holds this run's path, and in the rebuild the image's
    replacement, which `source` waits on, has already written the file.
    """

    _declared: str | None = field(default=None, init=False, repr=False)

    def source(self, image_path: pulumi.Input[str]) -> pulumi.Output[str]:
        """The disk's `source`: `image_path`, recorded here once it resolves, and waiting on what writes it."""

        async def declared() -> str:
            path = await resolve(image_path)
            self._declared = path
            return path

        return async_output(declared)

    def hooks(self, name: str) -> pulumi.ResourceHookBinding:
        """The disk's binding: `present` before every delete, registered under `name`.

        **State records the binding with the disk**, and a delete runs the
        hooks state recorded, by their recorded names: the guard holds on a
        disk once an `up` has run with it, and `name` is remembered like a
        resource's (declarative/physical.md §3, "Rebuilding the worker").
        """
        return pulumi.ResourceHookBinding(before_delete=[pulumi.ResourceHook(name, self.present)])

    def present(self, args: pulumi.ResourceHookArgs) -> None:
        """Refuse the disk's delete unless a file is at the path this run declared.

        A relative path is read against the program's working directory, which
        is the provider's as well (`connection_uri`).
        """
        path = self._declared
        if path is None:
            raise ImageMissing(
                f'this run declared no source for {args.urn}, so nothing shows its replacement could be created, '
                'and the disk is kept',
                path=None,
            )
        if not Path(path).is_file():
            raise ImageMissing(
                f'no file is at {path}, which {args.urn} would be created from again, so the disk is kept rather '
                "than deleted ahead of a create that cannot open it: `physical up --replace '<image URN>' "
                f"--replace '{args.urn}'` puts the file there before the disk is deleted, the image being the "
                'resource that writes it (operations.md §3.2)',
                path=path,
            )
