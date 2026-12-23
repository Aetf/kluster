"""One repository and the hygiene resources that must come with it (framework/github.md §3).

-   **`ManagedRepository` is one repository as a component**: the repository,
    its vulnerability alerts, the branch protection where the plan offers it,
    the labels and the variables its census row declares, and one Environment
    per census entry. Two repositories differ in census fields and parameters,
    and in no branch of the body.
-   **The census decides what exists, and the parameters carry what GitHub
    stores**: a repository's Environments and their gates, labels, variables
    and unattended merges are its row of `conventions.forge`; its description
    and its required check names arrive as parameters.
-   **The posture is written refusing, and `ALLOWED` is every exception**: a
    setting that decides what a person or a workflow may do past a
    repository's gates is refused unless `ALLOWED` names it beside its reason.
    The one loosening a repository asks for alone, unattended merging, is its
    census row's (`Repository.unattended_merges`), with the reason on that row.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import Enum, auto
from typing import final

import pulumi
import pulumi_github as github

from kluster import conventions
from putils import Component

__all__ = ('ALLOWED', 'LABEL_COLOR', 'Allowance', 'ManagedRepository')

#: The one color of every declared label (framework/github.md §3): a blue of
#: GitHub's default palette.
LABEL_COLOR = 'BFD4F2'


@final
class Allowance(Enum):
    """A setting every repository refuses unless `ALLOWED` names it.

    Each member is the permissive side of one GitHub setting, and the
    component reads only whether `ALLOWED` names it: a member absent there is
    sent to GitHub as the refusal.
    """

    #: A pull request may land as its commits rebased onto `main`.
    REBASE_MERGES = auto()
    #: A pull request may land as one squashed commit.
    SQUASH_MERGES = auto()
    #: A pull request may land as a merge commit.
    MERGE_COMMITS = auto()
    #: An admin may merge or push past `main`'s protection (`enforce_admins`
    #: off).
    ADMINS_PAST_PROTECTION = auto()
    #: `main` takes force pushes.
    FORCE_PUSHES = auto()
    #: `main` may be deleted.
    DELETING_MAIN = auto()
    #: `main`'s history may hold merge commits (`required_linear_history`
    #: off).
    NONLINEAR_HISTORY = auto()
    #: A pull request may merge with its required checks green on a branch
    #: behind `main` (`strict` off).
    STALE_MERGES = auto()
    #: An admin may deploy into a gated Environment without its reviewer.
    ADMINS_PAST_GATES = auto()
    #: The author of a change may approve its deployment into a gated
    #: Environment.
    SELF_REVIEW = auto()


#: Every exception to the refusing posture, each beside its reason. A setting
#: named here is the permissive one on every repository of this installation,
#: and one absent is refused, so this table is the whole of what the posture
#: allows.
ALLOWED: Mapping[Allowance, str] = {
    Allowance.REBASE_MERGES: (
        'a pull request has to land somehow, and a rebase is the one method that keeps both its authorship and '
        "`main`'s linear history: a squash rewrites authorship to the merging identity, which for an unattended "
        'merge is `noreply@github.com`, and a merge commit is the history `NONLINEAR_HISTORY` refuses'
    ),
    Allowance.SELF_REVIEW: (
        'the installation has one operator, who opens every change and is the only reviewer a gated Environment '
        'has, so self-review is the only review there can be: refused, it would make the gate impassable rather '
        'than stricter'
    ),
}


class ManagedRepository(Component, pulumi_type='kluster:forge:ManagedRepository'):
    """One repository of this installation, with everything that hangs off it."""

    def __init__(
        self,
        name: str,
        *,
        entry: conventions.forge.Repository,
        description: str,
        required_checks: Sequence[str],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        """
        :param entry: The census row this repository is declared from.
        :param description: What GitHub shows under the repository name.
        :param required_checks: The checks a pull request must pass before it
            may merge. Naming any is what asks for branch protection at all.
            Naming any on a private repository is refused as a `ValueError`.
            It has no default, so that a call site that lost the argument
            fails rather than taking the protection off `main`.
        """
        # A stack whose state holds the repositories under the type below
        # moves each onto this class's own at its next `up`, with nothing
        # replaced (style/pulumi.md, a type token is chosen). The alias goes
        # once that state carries this class's type.
        aliases = pulumi.ResourceOptions(aliases=[pulumi.Alias(type_='kluster:components:forge:ManagedRepository')])
        super().__init__(name, opts=pulumi.ResourceOptions.merge(opts, aliases))
        self.entry = entry

        if required_checks and not entry.plan_offers_public_features:
            # Checks the plan never enforces would leave a repository looking
            # guarded without being so (framework/github.md §2).
            raise ValueError(
                f"{entry.name}: required checks are named, but this account's plan offers no branch "
                f'protection on a private repository'
            )

        self.repository = github.Repository(
            name,
            name=entry.name,
            description=description,
            visibility='public' if entry.public else 'private',
            has_issues=True,
            has_projects=False,
            has_wiki=False,
            allow_rebase_merge=Allowance.REBASE_MERGES in ALLOWED,
            allow_squash_merge=Allowance.SQUASH_MERGES in ALLOWED,
            allow_merge_commit=Allowance.MERGE_COMMITS in ALLOWED,
            # The two settings an unattended merge needs (framework/github.md
            # §3). A repository whose merges are all a person's is sent
            # neither, which Pulumi reads as unset.
            allow_auto_merge=True if entry.unattended_merges is not None else None,
            allow_update_branch=True if entry.unattended_merges is not None else None,
            delete_branch_on_merge=True,
            security_and_analysis=_secret_scanning(entry),
            # A `pulumi destroy` of this stack must not be able to delete the
            # repository that contains the stack.
            archive_on_destroy=True,
            opts=self.child_opts(protect=True),
        )

        #: Everything below is a property of the repository, so it hangs off
        #: that rather than off the component.
        on_repository = pulumi.ResourceOptions(parent=self.repository)
        #: The same, for a property the repository holds once under the name or
        #: key the program states: its replacement deletes before it creates
        #: (style/pulumi.md, "Resources and their contents"), and each
        #: declaration says what GitHub would do with a create first.
        replaced_delete_first = pulumi.ResourceOptions.merge(
            on_repository, pulumi.ResourceOptions(delete_before_replace=True)
        )

        # Its own resource rather than the `Repository` field of the same
        # name, which the provider deprecated in favor of exactly this.
        self.alerts = github.RepositoryVulnerabilityAlerts(
            name,
            repository=self.repository.name,
            enabled=True,
            # One setting per repository, which a create enables where it
            # stands and a delete disables: created before the delete, a
            # replacement would end with the alerts off.
            opts=replaced_delete_first,
        )

        # Why a label a program branches on is a resource is
        # framework/github.md §3, "Labels".
        self.labels = {
            label.name: github.IssueLabel(
                f'{name}-{label.name}',
                repository=self.repository.name,
                name=label.name,
                color=LABEL_COLOR,
                description=label.description,
                # Stated as well, and GitHub refuses a second label under it,
                # but the provider's diff already replaces it delete-first:
                # the bridge does for a `name` it would otherwise auto-name.
                opts=on_repository,
            )
            for label in entry.labels
        }

        # The value is public, from the census row. One that would have to be
        # a secret is a register row and never a variable (framework/github.md
        # §3, "Repository variables").
        self.variables = {
            variable.name: github.ActionsVariable(
                f'{name}-{variable.name}',
                repository=self.repository.name,
                variable_name=variable.name,
                value=variable.value,
                # The name is the variable's address in the repository, and
                # GitHub refuses a second variable under it, so a replacement
                # created before the delete would fail.
                opts=replaced_delete_first,
            )
            for variable in entry.variables
        }

        # `strict` is "the branch must be up to date": without it, a green
        # check describes code that was never combined with what is on `main`.
        self.protection = (
            github.BranchProtection(
                f'{name}-main',
                repository_id=self.repository.node_id,
                pattern='main',
                required_status_checks=[
                    {'strict': Allowance.STALE_MERGES not in ALLOWED, 'contexts': list(required_checks)}
                ],
                required_linear_history=Allowance.NONLINEAR_HISTORY not in ALLOWED,
                allows_deletions=Allowance.DELETING_MAIN in ALLOWED,
                allows_force_pushes=Allowance.FORCE_PUSHES in ALLOWED,
                # Enforced on the account owner too, while `ALLOWED` lets no
                # admin past. What a merge to `main` then implies, and what it
                # does not, is framework/github.md §3, "Branch protection on
                # `main`".
                enforce_admins=Allowance.ADMINS_PAST_PROTECTION not in ALLOWED,
                # A repository holds one rule per pattern, and GitHub refuses
                # a second for `main`, so a replacement created before the
                # delete would fail.
                opts=replaced_delete_first,
            )
            if required_checks
            else None
        )

        # An entry decides which branches may deploy into its Environment and
        # whether a reviewer stands in front of it (framework/github.md §3).
        # Everything else is the same in all of them.
        self.environments = {
            environment.name: github.RepositoryEnvironment(
                f'{name}-{environment.name}',
                repository=self.repository.name,
                environment=environment.name,
                deployment_branch_policy=(
                    {'protected_branches': True, 'custom_branch_policies': False}
                    if environment.branches is conventions.forge.BranchPolicy.PROTECTED_ONLY
                    else None
                ),
                reviewers=_reviewers(environment),
                # Both settings only qualify a reviewer, so an ungated
                # Environment is sent neither: Pulumi drops a `None` input.
                prevent_self_review=(Allowance.SELF_REVIEW not in ALLOWED) if environment.gated else None,
                can_admins_bypass=(Allowance.ADMINS_PAST_GATES in ALLOWED) if environment.gated else None,
                # The name is stated, and GitHub creates an Environment by
                # create-or-update: created before the delete, a replacement
                # would write into the existing Environment, and the closing
                # delete would remove it. Deleted first, it stands again
                # afterwards, though bare: the secrets the register pushes
                # into it (framework/github.md §4) go with the delete in
                # either order.
                opts=replaced_delete_first,
            )
            for environment in entry.environments
        }

        self.register_outputs({'full_name': self.repository.full_name})


def _secret_scanning(
    entry: conventions.forge.Repository,
) -> github.RepositorySecurityAndAnalysisArgsDict | None:
    """Secret scanning and its push protection, on the repositories that can have them.

    Which those are, and why, is `Repository.plan_offers_public_features`.
    """
    if not entry.plan_offers_public_features:
        return None
    return {
        'secret_scanning': {'status': 'enabled'},
        'secret_scanning_push_protection': {'status': 'enabled'},
    }


def _reviewers(
    environment: conventions.forge.Environment,
) -> list[github.RepositoryEnvironmentReviewerArgsDict] | None:
    """Who stands in front of a gated Environment, and nobody in front of the rest.

    The reviewer is the account owner (framework/github.md §3, "The reviewer
    gate on `physical`"). A reviewer list is what makes an Environment a gate,
    so an ungated entry gets none rather than an empty one.
    """
    if not environment.gated:
        return None
    return [{'users': [conventions.forge.ACCOUNT.user_id]}]
