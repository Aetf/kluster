"""`dispatch`: the command line.

    dispatch status
    dispatch file --title <title> --body-file <file> --label <label>... [--milestone <milestone>] [--blocks <issue>]
    dispatch claim <issue> <brief> [--operator-word <quote>]
    dispatch abandon <issue> [--dispatch <name>] [--note <where the work stands>] [--operator-word <quote>]
    dispatch audit
    dispatch gates <pr>
    dispatch gates calibrate <gate>
    dispatch gates harvest <pr>...
    dispatch gates appeal <pr> <report>
    dispatch merge <pr> <head> (--queue | --land) [--remains <what remains>]
                   [--operator-word <quote> [--past <check>...] [--step <what a preview of physical showed>]]
    dispatch land [<pr>]
    dispatch hold <issue> (<why> | --lift [<why>])
    dispatch push <branch> [--drop]
    dispatch pr open --head <branch> --title <title> --body-file <file>
    dispatch pr edit <pr> [--title <title>] [--body-file <file>]
    dispatch say <to> (<text> | --body-file <file>)
    dispatch listen --minutes <n> [--place <place> | --keep <directory>]

Run from the dispatcher's checkout — `push` from the workspace its work is in,
and `pr` from either — under `mise x uv -- uv run`, which puts the pinned `gh`
and `jj` on `PATH`. `claim`, `abandon`, `merge`, `land`, `hold`, `say` and `listen`
name the dispatcher by `DISPATCH_SESSION`, which the session sets to a text of
its own, and refuse without it, while `status` says then nothing of what the
session holds. Every command that asks a model gate (`gates/`) asks with the
key the register files for them, and nothing else here reads it: today `gates`
and `gates calibrate`, and `claim`, which asks about the brief.
docs/framework/dispatch.md is the protocol.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from datetime import timedelta
from pathlib import Path

import anthropic

from kluster.lib import Refused, workstation

from . import (
    audit,
    brief,
    channel,
    claim,
    deploy,
    filing,
    holds,
    hooks,
    ledger,
    merge,
    pr,
    prcheck,
    products,
    push,
    record,
    status,
    train,
)
from .forge import CODE, LEDGER, ForgeError, Gh, Wait
from .gates import appeal, calibrate, calibration, cases, comment, gate, harvest, model, run
from .gates.forge import GateGh

log = logging.getLogger(__name__)

#: The exit of a run that did what it was asked.
DONE = 0
#: The exit of a run that was refused, or that left undone what it was asked for.
REFUSED = 1

#: The variable that names the dispatcher session: a text no other session has, the same for as long as the session
#: holds a claim. It is a name and proves nothing.
SESSION = 'DISPATCH_SESSION'
#: What a session's name is made of.
SESSION_NAME = re.compile(ledger.SESSION)

#: The steps of `dispatch gates` beside the check of a pull request, which is `dispatch gates <pr>`.
GATE_STEPS = ('calibrate', 'harvest', 'appeal')
#: The name the check of a pull request is parsed under, which `<pr>` alone stands for.
RUN = 'run'

_WORD_HELP = "the operator's words, quoted whole, licensing what would otherwise refuse; recorded beside the claim"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='dispatch',
        description='The dispatch protocol of docs/framework/dispatch.md: each step refuses on its preconditions.',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    _ = commands.add_parser(
        'status',
        help='say what this session holds and the next command of each, and what nobody does',
        description=(
            'Warn when this checkout is behind main, say where each dispatch of this session stands, with the next '
            'command, and then what waits for anybody. It writes nothing (dispatch.md §1).'
        ),
    )
    filing_ = commands.add_parser(
        'file',
        help='file a ledger issue',
        description='File a task carrying area/* and kind/*, on a milestone or on none.',
    )
    _ = filing_.add_argument('--title', required=True)
    _ = filing_.add_argument('--body-file', type=Path, required=True)
    _ = filing_.add_argument('--label', action='append', default=[], help='repeated, one label each')
    _ = filing_.add_argument('--milestone', help='the title of an open one, where the task is part of its goal')
    _ = filing_.add_argument(
        '--blocks',
        type=int,
        metavar='ISSUE',
        help='the ledger issue that waits for this one: its pull request lands once this one is closed',
    )
    claiming = commands.add_parser(
        'claim',
        help='label an issue in-flight and post its dispatch record',
        description='Label an issue in-flight and post its dispatch record (dispatch.md §2).',
    )
    _ = claiming.add_argument('issue', type=int)
    _ = claiming.add_argument('brief', type=Path, help='the brief, opening with its front matter')
    _ = claiming.add_argument('--operator-word', help=_WORD_HELP)
    abandoning = commands.add_parser(
        'abandon',
        help="end an issue's dispatches, or one of them",
        description=(
            "Post an end record naming the issue's live dispatches, or the one --dispatch names, and take the claim "
            'label off once none stays live. No workspace is touched. One of another session is ended once that has '
            "given no sign for 24 hours, or on the operator's word (dispatch.md §2.1)."
        ),
    )
    _ = abandoning.add_argument('issue', type=int)
    _ = abandoning.add_argument(
        '--dispatch',
        metavar='NAME',
        help=(
            'end this one live dispatch alone: its workspace or its branch, or, where another has that too, all of '
            "its name, as 'workspace <workspace> on branch <branch>'"
        ),
    )
    _ = abandoning.add_argument('--note', help='where the work stands, for the session that goes on with it')
    _ = abandoning.add_argument('--operator-word', help=_WORD_HELP)
    _ = commands.add_parser('audit', help="list the ledger's anomalies", description="List the ledger's anomalies.")
    gating = commands.add_parser(
        'gates',
        help="check a pull request's content against its dispatch, and ask the model gates about it",
        description=(
            'Check a pull request: its description, its paths, its host names and its sweep, then the model gates its '
            'paths trigger, whose findings it posts in one comment (model-gates.md §2.1). The steps below keep the '
            'model gates honest.'
        ),
        usage='dispatch gates <pr> | calibrate <gate> | harvest <pr>... | appeal <pr> <report>',
    )
    steps = gating.add_subparsers(dest='step', required=True, metavar='<pr> | ' + ' | '.join(GATE_STEPS))
    running = steps.add_parser(RUN)
    _ = running.add_argument('pr', type=int)
    calibrating = steps.add_parser(
        'calibrate',
        help=(
            'measure a gate against its history and write its record, or refuse where the run measured too little '
            'or the gate did worse than its record'
        ),
        description=(
            'Ask a gate about every pull request of its history, with examples drawn from every other pull '
            "request's cases, print each case with what the gate made of it and each place a sample found with its "
            'reason, and write its calibration record. Where the record measured another prompt, canonical text or '
            'model, that gate is asked beside it in the same run; where it measured another harness or example '
            "selection, the record's score stands in for it; and the record is written only where the gate as the "
            'checkout holds it does no worse. A run in which a sample answered nothing, that made a finding no case '
            'confirms, or that did worse writes none and refuses (model-gates.md §3).'
        ),
    )
    _ = calibrating.add_argument('gate', help='the gate, by the name of its directory with - for _')
    harvesting = steps.add_parser(
        'harvest',
        help="record the cases the reviews and rulings on pull requests tag in each gate's history",
        description=(
            "Record each place a review or a ruling tags [gate:<name>] or [gate:<name> clean] in that gate's cases, "
            'replacing the case held there as model-gates.md §3.2 says.'
        ),
    )
    _ = harvesting.add_argument('prs', type=int, nargs='+', metavar='pr')
    appealing = steps.add_parser(
        'appeal',
        help="record a builder's appeals of gate findings",
        description="Write each `Gate appeal:` line of a builder's report into the findings comment of the head.",
    )
    _ = appealing.add_argument('pr', type=int)
    _ = appealing.add_argument('report', type=Path, help="a file holding the builder's report")
    merging = commands.add_parser(
        'merge',
        help='queue a pull request at main, and optionally land it',
        description=(
            'Queue a pull request at the head its review read, which any session then lands with `dispatch land`, '
            'or queue it and stay until it is deployed with `--land` (dispatch.md §2.1). The close-out of one that '
            'has merged already is queued the same way.'
        ),
        usage=(
            'dispatch merge <pr> <head> (--queue | --land) [--remains REMAINS] '
            '[--operator-word OPERATOR_WORD [--past CHECK ...] [--step SHOWN]]'
        ),
    )
    _ = merging.add_argument('pr', type=int)
    _ = merging.add_argument('head', help='the full head SHA its latest review read')
    waiting = merging.add_mutually_exclusive_group(required=True)
    _ = waiting.add_argument('--queue', action='store_true', help='queue it, and return')
    _ = waiting.add_argument(
        '--land',
        action='store_true',
        help=(
            'go on until the pull request is deployed, left out, or held, which takes the runs of the train and then '
            'the run of its deploy'
        ),
    )
    _ = merging.add_argument(
        '--remains', help='what is left of an issue the merge leaves open, for the comment on it (§4)'
    )
    _ = merging.add_argument(
        '--operator-word',
        help=(
            "the operator's words, quoted whole: they license the landing past the stack previews --past names, which "
            'its end record quotes beside each of them that did not pass, or the resource step --step names'
        ),
    )
    _ = merging.add_argument(
        '--past',
        action='append',
        default=[],
        metavar='CHECK',
        help='repeated, one stack preview each by its check name, as `preview (k8s-base)`: what the word licenses',
    )
    _ = merging.add_argument(
        '--step',
        metavar='SHOWN',
        help='what a preview of `physical` showed of a resource step the deploy makes, whose approval the word covers',
    )
    landing = commands.add_parser(
        'land',
        help='land what is queued at main, or follow one queued pull request to its deploy',
        description=(
            'Land what is queued at `main`, whoever queued it, end each dispatch, and follow the deploy '
            '(dispatch.md §2.1). Without `<pr>`, it drains what can move, follows its deploy, and stops once nothing '
            'remains held behind a deploy alert. With `<pr>`, it takes over or follows that pull request until it is '
            'deployed, left out, or held, without queueing or checking dispatch ownership.'
        ),
        usage='dispatch land [<pr>]',
    )
    _ = landing.add_argument(
        'pr',
        type=int,
        nargs='?',
        help='a queued pull request to land or follow to its deploy; omit to land the queue',
    )
    holding = commands.add_parser(
        'hold',
        help='hold `main` for an issue, or lift that',
        description=(
            'Hold `main`: say why on the issue, and let nothing land but a pull request whose description names it, '
            'and the repair of a failed deploy (dispatch.md §2.1).'
        ),
    )
    _ = holding.add_argument('issue', type=int)
    _ = holding.add_argument('why', nargs='?', help='what holds `main` and what ends it, for every other session')
    _ = holding.add_argument('--lift', action='store_true', help='let the others land again')
    pushing = commands.add_parser(
        'push',
        help='push a round of work from its workspace, and print the full SHA of the head pushed',
        description=(
            'Push `@-`, under an empty `@`, to the branch: its first round or one more. It refuses, with what to do '
            'next, what is no round of the branch, carries nothing, or takes work off the forge, and says what a move '
            'that is not forward was (dispatch.md §1.2). The head it pushed is the last line it prints.'
        ),
    )
    _ = pushing.add_argument('branch')
    _ = pushing.add_argument(
        '--drop', action='store_true', help='let the commits go that a refusal says the push takes off the forge'
    )
    pulling = commands.add_parser(
        'pr',
        help='open or edit a pull request of the code repository',
        description=(
            'Open a pull request into `main` or edit an open one over REST, holding its title and description to '
            "its dispatch's rules before writing (dispatch.md §2.1)."
        ),
    )
    pr_steps = pulling.add_subparsers(dest='pr_command', required=True)
    opening = pr_steps.add_parser(
        'open',
        help='open a pull request from a branch into main',
        description=(
            "Validate the branch's live dispatch, RFC title prefix and §1.1 description form, then open the pull "
            'request into `main` and print its URL.'
        ),
    )
    _ = opening.add_argument('--head', required=True, help='the branch the brief names')
    _ = opening.add_argument('--title', required=True)
    _ = opening.add_argument('--body-file', type=Path, required=True)
    editing = pr_steps.add_parser(
        'edit',
        help="edit an open pull request's title or description",
        description=(
            "Validate the provided fields against the pull request's live dispatch, then update the pull request "
            'and print its URL.'
        ),
    )
    _ = editing.add_argument('pr', type=int)
    _ = editing.add_argument('--title')
    _ = editing.add_argument('--body-file', type=Path)
    saying = commands.add_parser(
        'say',
        help='write to the other dispatcher sessions, or on an issue or a pull request',
        description=(
            'Write a message on the channel, where it reaches the sessions that listen, or a comment on an issue or a '
            'pull request, where it reaches the one that holds it (dispatch.md §4). A pull request is public.'
        ),
    )
    _ = saying.add_argument(
        'to',
        help=f"`{channel.ALL}`, a session's `{SESSION}` in full, or `{LEDGER}#<n>` or `{CODE}#<n>`",
    )
    words = saying.add_mutually_exclusive_group(required=True)
    _ = words.add_argument('text', nargs='?')
    _ = words.add_argument('--body-file', type=Path, help='a file that holds the text')
    listening = commands.add_parser(
        'listen',
        help='wait for what concerns this session',
        description=(
            'Wait until another session writes to this one or to all, or somebody comments on an issue or a pull '
            'request this session holds, or a decision/* label changes there. Print that, and the place read to, '
            'which the next call takes. Where nothing comes, it says so and exits 0 as well (dispatch.md §4).'
        ),
    )
    _ = listening.add_argument('--minutes', type=int, required=True, help='how long to wait at most')
    begin = listening.add_mutually_exclusive_group()
    _ = begin.add_argument(
        '--place', help='where the last call ended, or a time; without it, hear what is written from now on'
    )
    _ = begin.add_argument(
        '--keep',
        type=Path,
        metavar='DIRECTORY',
        help="a directory to keep the place in from call to call, in a file of the session's own",
    )
    return parser


def _gates(number: int) -> int:
    forge = GateGh()
    git = prcheck.Git(workstation.repo_root())
    report = prcheck.gates(forge, git, number)
    for check, note in report.notes:
        log.info('%s: %s', check.value, note)
    for check, finding in report.findings:
        log.error('%s: %s', check.value, finding)
    log.info('#%d: %d findings of the checks that ask no model', number, len(report.findings))
    posted = run.review(forge, git, number, gate.discover(), run.messages)
    for ran in posted.evidence.gates if posted is not None else ():
        if ran.unheard:
            log.warning('%s, %s: %s', ran.gate, ran.status, ran.said)
        for entry in ran.findings:
            log.warning('%s, %s: %s%s', ran.gate, ran.status, entry.place, ' (appealed)' if entry.appeal else '')
    if posted is not None and posted.unasked:
        log.error('#%d: the model gates judged nothing, since none of those it triggers could be asked', number)
    elif run.refuses(0, posted):
        log.error(
            '#%d: a blocking gate holds a finding or an undecided place no appeal answers, or gave no verdict', number
        )
    return REFUSED if run.refuses(len(report.findings), posted) else DONE


def _gate_step(args: argparse.Namespace) -> int:
    if args.step == RUN:
        return _gates(args.pr)
    if args.step == 'calibrate':
        root = workstation.repo_root()
        try:
            calibrated = calibrate.calibrate(gate.named(args.gate), root, run.messages, GateGh(), prcheck.Git(root))
        except calibrate.Refusal as exc:
            print(exc.report())
            log.error('refused: %s', exc)
            return REFUSED
        print(calibrated.report())
        log.info('%s: %s', args.gate, calibrated.record.status)
        for shortfall in calibrated.record.shortfalls():
            log.warning('%s: %s', args.gate, shortfall)
        return DONE
    if args.step == 'harvest':
        harvested = harvest.harvest(
            GateGh(), harvest.HarvestGit(workstation.repo_root()), list[int](args.prs), gate.discover()
        )
        for note in harvested.notes:
            log.warning('%s', note)
        for name, added in harvested.appended.items():
            log.info('%s: %d cases appended', name, len(added))
        return DONE
    appealed = appeal.record(GateGh(), args.pr, Path(args.report).read_text())
    log.info('#%d: appeals recorded at %s', args.pr, appealed.head[:12])
    return DONE


def asked(args: argparse.Namespace) -> merge.Asked:
    """The pull request `dispatch merge` is given to queue."""
    return merge.Asked.of(
        args.pr,
        args.head,
        remains=args.remains,
        operator_word=args.operator_word,
        past=list[str](args.past),
        step=args.step,
    )


def _merge(forge: Gh, args: argparse.Namespace, session: str) -> int:
    rules = merge.rules()
    given, repository = asked(args), merge.Jj(workstation.repo_root())
    issue = merge.queue(forge, repository, given, session)
    blockers = holds.blockers(forge, issue) if issue is not None else ()
    for blocker in blockers:
        log.warning(
            '#%d is blocked by %s, which blocks #%d: it stays in the queue until that is closed',
            args.pr,
            blocker,
            issue,
        )
    if args.queue:
        landed = merge.last_landed(forge)
        last = f'at {landed:%Y-%m-%d %H:%M} UTC' if landed is not None else 'longer ago than the forge lists'
        if blockers:
            log.info(
                '#%d stays in the queue until its blockers are closed, then any session lands it with '
                '`dispatch land`; a session last moved main %s',
                args.pr,
                last,
            )
        else:
            log.info(
                '#%d waits for any session to land it with `dispatch land`; a session last moved main %s',
                args.pr,
                last,
            )
        return DONE
    out = train.land(forge, repository, session, pull=args.pr, built=products.Products(), rules=rules)
    return REFUSED if args.pr in out else DONE


def _land(forge: Gh, args: argparse.Namespace, session: str) -> int:
    rules = merge.rules()
    repository = merge.Jj(workstation.repo_root())
    out = train.land(forge, repository, session, pull=args.pr, built=products.Products(), rules=rules)
    return REFUSED if args.pr is not None and args.pr in out else DONE


def _keep(file: Path, place: channel.Place) -> None:
    """Write `place` to `file`, whole or not at all."""
    file.parent.mkdir(parents=True, exist_ok=True)
    written = file.with_name(f'{file.name}.new')
    _ = written.write_text(f'{place}\n')
    _ = written.replace(file)


def _listen(forge: Gh, args: argparse.Namespace, session: str) -> int:
    wait = Wait(poll=channel.POLL)
    file = Path(args.keep) / session if args.keep is not None else None
    given: str | None = file.read_text() if file is not None and file.exists() else args.place
    place = channel.Place.read(given) if given is not None else channel.Place.of(wait.now())
    if file is not None:
        _keep(file, place)  # a first call that is stopped has the next begin where it did
    heard = channel.listen(forge, session, place, timedelta(minutes=args.minutes), wait)
    for item in heard.items:
        print(item, end='\n\n')
    if not heard.items:
        print(f'nothing came in {args.minutes} minutes')
    print(f'place: {heard.place}', flush=True)
    if file is not None:
        _keep(file, heard.place)  # after the messages: what stops the command before this has them come again
    return DONE


def _run(args: argparse.Namespace) -> int:
    if args.command == 'gates':
        return _gate_step(args)
    if args.command == 'push':
        print(push.push(workstation.repo_root(), args.branch, drop=args.drop), flush=True)
        return DONE
    forge = Gh()
    if args.command == 'pr':
        if args.pr_command == 'open':
            url = pr.open_pull(forge, head=args.head, title=args.title, body=Path(args.body_file).read_text())
        else:
            body = Path(args.body_file).read_text() if args.body_file is not None else None
            url = pr.edit_pull(forge, args.pr, title=args.title, body=body)
        print(url, flush=True)
        return DONE
    if args.command == 'file':
        log.info(
            'filed %s',
            filing.file(
                forge,
                title=args.title,
                body=Path(args.body_file).read_text(),
                labels=list[str](args.label),
                milestone=args.milestone,
                blocks=args.blocks,
            ),
        )
        return DONE
    if args.command == 'audit':
        findings = audit.audit(forge, hooks.Jj(workstation.repo_root()).workspaces(), products.Products())
        for finding in findings:
            print(finding)
        log.info('%d findings', len(findings))
        return DONE
    session = os.environ.get(SESSION, '')
    if args.command == 'status':
        named = session if SESSION_NAME.fullmatch(session) is not None else None
        if named is None:
            log.warning('%s is %r, which names no session, so nothing is said of what this one holds', SESSION, session)
        root = workstation.repo_root()
        here = hooks.Jj(root).workspaces
        print(
            status.status(
                Gh(once=True),
                named,
                Wait().now(),
                here,
                products.Products(),
                lambda commit: status.contains(root, commit),
                jj=(root / '.jj').exists(),
            )
        )
        return DONE
    if SESSION_NAME.fullmatch(session) is None:
        log.error(
            '%s is %r, and a record names the dispatcher session by it: set it to a text of letters, digits, `-` '
            'and `_` that is this session alone, the same one its claims were made under (dispatch.md §2.1)',
            SESSION,
            session,
        )
        return REFUSED
    if args.command == 'abandon':
        abandoned = claim.abandon(forge, args.issue, session, args.operator_word, args.dispatch, note=args.note)
        log.info('#%d: ended %s', args.issue, '; '.join(map(str, abandoned.ended)) or 'no named dispatch')
        if abandoned.standing:
            log.info('#%d stays claimed by %s', args.issue, '; '.join(str(d.name) for d in abandoned.standing))
        else:
            log.info('#%d is no longer claimed', args.issue)
        return DONE
    if args.command == 'merge':
        return _merge(forge, args, session)
    if args.command == 'land':
        return _land(forge, args, session)
    if args.command == 'hold':
        if args.lift:
            holds.lift(forge, args.issue, args.why, session)
            log.info('#%d holds `main` no longer', args.issue)
        else:
            holds.hold(forge, args.issue, args.why or '', session)
            log.info('#%d holds `main`: `dispatch hold %d --lift` lifts it', args.issue, args.issue)
        return DONE
    if args.command == 'say':
        text = args.text if args.body_file is None else Path(args.body_file).read_text()
        log.info('said at %s', channel.say(forge, session, args.to, text))
        return DONE
    if args.command == 'listen':
        return _listen(forge, args, session)
    file = Path(args.brief)
    dispatch = claim.Dispatch(brief.read(file.read_bytes()), session, args.operator_word, file.name)
    verdict = claim.claim(forge, dispatch, args.issue, built=products.Products())
    for passed in verdict.passed:
        log.warning("past on the operator's word: %s", passed)
    for overlap in verdict.overlaps:
        log.warning('overlap, recorded and settled at merge: %s', overlap)
    for blocker in verdict.blockers:
        log.warning('blocked by %s: the pull request of #%d lands once that is closed', blocker, args.issue)
    for design in verdict.finished_designs:
        log.warning('finished design left live on #%d: %s', args.issue, design)
    log.info('#%d is claimed', args.issue)
    return DONE


def arguments(argv: list[str]) -> list[str]:
    """`argv` with `dispatch gates <pr>` spelled as the step it is parsed under."""
    if len(argv) >= 2 and argv[0] == 'gates' and argv[1] not in GATE_STEPS and not argv[1].startswith('-'):
        return ['gates', RUN, *argv[1:]]
    return argv


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s', stream=sys.stderr)
    args = build_parser().parse_args(arguments(sys.argv[1:] if argv is None else argv))
    try:
        return _run(args)
    except (claim.Refused, appeal.AppealRefused) as exc:
        for refusal in exc.refusals:
            log.error('refused: %s', refusal)
    except deploy.Stopped as exc:
        log.error('stopped: %s', exc)
    except (
        brief.BriefRefused,
        calibration.RecordUnreadable,
        cases.CasesUnreadable,
        claim.WordRefused,
        merge.NoWord,
        comment.EvidenceTooLong,
        comment.EvidenceUnreadable,
        gate.GateUnreadable,
        model.KeyMissing,
        anthropic.APIError,
        filing.FilingRefused,
        prcheck.PullUnreadable,
        record.RecordUnreadable,
        ForgeError,
        Refused,
        OSError,
    ) as exc:
        log.error('refused: %s', exc)
    return REFUSED
