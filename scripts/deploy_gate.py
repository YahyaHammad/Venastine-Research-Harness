#!/usr/bin/env python3
r"""scripts/deploy_gate.py -- whether a commit may go to the hosted demo.

ROADMAP_v3 §79 (HD9, amended in batch 169). The owner's rule: EVERY CI check
on the commit passes before anything deploys. HD9 used to wait for tests.yml
alone, and `main` has no required checks to lean on -- its ruleset refuses
deletion and force pushes, nothing else -- so the commit that landed is
judged here, check by check, by GitHub's own record of it.

    python scripts/deploy_gate.py --repo OWNER/NAME --sha SHA --trigger local

deploy-demo.yml runs this as the first job of every run, before any job that
holds a secret. It wakes once per CI workflow that finishes on a push to
`main`, so most runs find something still running and WAIT; the run woken by
the last one to finish finds everything done and says DEPLOY.

THE VERDICTS, in the order they are decided:

  * refuse -- the trigger is not a push to `main` from this repository. A
    `workflow_run` job's `github.ref` is ALWAYS the default branch, whatever
    branch the CI run was for, so an environment's branch rule cannot make
    this check and the script makes it itself.
  * rehearse -- a manual run asked for a dry run, or is not on `main`.
  * superseded -- the commit is no longer `main`'s tip; the newer commit's
    own CI decides that one.
  * refuse -- a required workflow's push run did not succeed, or a counted
    check run ended in anything but success or skipped. COUNTED means every
    check run on the commit except the deploy workflow's own, wiki.yml's,
    which copies the released pages to the wiki, and GitHub's `dynamic` runs
    (Dependabot's version updates): none of them checks the code. So a job a workflow lets fail (compat's py313-info and
    py314-info) refuses, and so does a scheduled run that failed on the
    same commit.
  * refuse -- code scanning has an open alert on `main` of security
    severity high or critical (batch 170, the owner's choice). CodeQL on a
    push uploads its alerts and fails nothing -- the `CodeQL` check is
    posted on pull requests only -- so without this a new alert on a direct
    push passed every check above. The alerts are read for `main`, whose
    latest analysis is this commit's once its codeql run has finished, and
    an alert list that cannot be read stops the deploy rather than passing.
  * wait -- a required workflow has no push run yet, or a counted check run
    has not finished. A wait is STRANDED when nothing it waits for will
    wake deploy-demo.yml again: every unfinished run is a tag push's, a
    schedule's, a manual run's or another app's, never a push to `main` of
    a workflow the deploy listens for.
  * deploy -- none of the above.

A STRANDED WAIT IS ASKED AGAIN, NOT ENDED (batch 211, the owner's choice).
Pushing a release tag runs publish.yml on `main`'s tip, and that run counts:
the rule is every check on the commit. (A tag re-ran every CI workflow too,
until they were limited to pull requests and `main`.) But deploy-demo.yml
wakes only for runs on `main`, so the last of those found the tag's still
going, said
WAIT, and ended, and nothing woke the deploy again. No release commit
deployed: all seven runs for 4a08b96 (v0.3.3) ended in WAIT. With
`--linger SECONDS` the gate asks again every LINGER_POLL_S while the wait
is stranded, up to that budget; a wait `main`'s own runs will end is left
to them, as before.

WHICH WORKFLOWS ARE REQUIRED comes from the workflow files themselves: every
one with a `push` trigger that reaches `main`. deploy-demo.yml's
`workflow_run` list must name exactly those, and test_docs_consistency.py
holds the two together, so a new CI workflow cannot be left out of the gate.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = ROOT / ".github" / "workflows"
DEPLOY_WORKFLOW = ".github/workflows/deploy-demo.yml"
WIKI_WORKFLOW = ".github/workflows/wiki.yml"
BRANCH = "main"
API = "https://api.github.com"

DEPLOY, REHEARSE, WAIT, SUPERSEDED, REFUSE = (
    "deploy", "rehearse", "wait", "superseded", "refuse")
PASSED = frozenset({"success", "skipped"})
# GitHub's own runs (Dependabot's version updates, Pages builds). They show
# on the commit as check runs and say nothing about whether its code passes.
IGNORED_EVENTS = frozenset({"dynamic"})
# Workflows that check nothing about the code. wiki.yml runs on the release
# tag, so it shows on `main`'s tip: a wiki that could not be pushed to would
# otherwise hold back a demo it has nothing to do with.
UNCOUNTED_WORKFLOWS = frozenset({DEPLOY_WORKFLOW, WIKI_WORKFLOW})
# An open code scanning alert at one of these security severities holds the
# deploy. Medium and low security alerts, and quality notes, which carry no
# security severity at all, are triaged rather than gated.
BLOCKING_SEVERITIES = frozenset({"critical", "high"})
# How often a stranded wait asks again. A release tag's runs finished within
# two minutes of main's on 4a08b96; deploy-demo.yml gives it twenty.
LINGER_POLL_S = 30
# Seams for the tests, which must not wait in real time.
_clock = time.monotonic
_sleep = time.sleep


class GateError(Exception):
    """The gate could not reach a verdict; nothing may deploy."""


@dataclass(frozen=True)
class Workflow:
    path: str  # ".github/workflows/tests.yml", as the runs API names it
    name: str  # what a `workflow_run` trigger lists


@dataclass(frozen=True)
class Trigger:
    kind: str                  # "workflow_run", "workflow_dispatch" or "local"
    repository: str            # this repository, OWNER/NAME
    run_event: str = ""        # workflow_run: the event the CI run was for
    head_branch: str = ""      # workflow_run: the branch it ran on
    head_repository: str = ""  # workflow_run: where that branch lives
    ref: str = ""              # workflow_dispatch: github.ref
    dry_run: bool = False      # workflow_dispatch: the input


@dataclass
class Verdict:
    verdict: str
    reasons: list = field(default_factory=list)
    # A WAIT that nothing still running will end by waking the deploy.
    stranded: bool = False


# ---------------------------------------------------------------------------
# ---- Which workflows are required -----------------------------------------
# ---------------------------------------------------------------------------

def _triggers(doc: dict) -> dict:
    # PyYAML reads the bare key `on` as the boolean True (YAML 1.1).
    on = doc.get("on", doc.get(True))
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return dict.fromkeys(on)
    return on or {}


def _matches(patterns, branch: str) -> bool:
    """GitHub's filter rule for a name with no slash: patterns in order, a
    `!` pattern negating what came before it."""
    hit = False
    for pattern in patterns:
        negated = pattern.startswith("!")
        if fnmatch.fnmatchcase(branch, pattern.lstrip("!")):
            hit = not negated
    return hit


def _push_reaches(push, where: str) -> bool:
    if push is None:
        return True
    if push.get("paths") is not None or push.get("paths-ignore") is not None:
        raise GateError(
            f"{where} filters its push trigger by path, so a push to {BRANCH} "
            f"can leave it unrun and the gate would wait for it forever")
    branches, ignored = push.get("branches"), push.get("branches-ignore")
    if branches is not None:
        return _matches(branches, BRANCH)
    if ignored is not None:
        return not _matches(ignored, BRANCH)
    # `tags:` alone means tag pushes only (publish.yml).
    return push.get("tags") is None and push.get("tags-ignore") is None


def required_workflows(workflow_dir: Path = WORKFLOW_DIR) -> list:
    """Every workflow a push to `BRANCH` runs, except the deploy itself."""
    found = []
    for path in sorted(workflow_dir.glob("*.y*ml")):
        rel = f".github/workflows/{path.name}"
        if rel == DEPLOY_WORKFLOW:
            continue
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        triggers = _triggers(doc)
        if "push" not in triggers:
            continue
        if not _push_reaches(triggers["push"], rel):
            continue
        if not doc.get("name"):
            raise GateError(f"{rel} has no `name:`, which is what a "
                            f"workflow_run trigger lists")
        found.append(Workflow(rel, doc["name"]))
    if not found:
        raise GateError(f"no workflow runs on a push to {BRANCH}; there is "
                        f"nothing to wait for, so nothing may deploy")
    return found


# ---------------------------------------------------------------------------
# ---- The verdict ----------------------------------------------------------
# ---------------------------------------------------------------------------

def _trigger_verdict(trigger: Trigger):
    if trigger.kind == "workflow_run":
        expected = (trigger.run_event, trigger.head_branch,
                    trigger.head_repository)
        if expected != ("push", BRANCH, trigger.repository):
            return Verdict(REFUSE, [
                f"woken by a {trigger.run_event or '?'} run on "
                f"{trigger.head_repository or '?'}:{trigger.head_branch or '?'}"
                f", not a push to {BRANCH} in {trigger.repository}"])
        return None
    if trigger.kind == "workflow_dispatch":
        if trigger.dry_run or trigger.ref != f"refs/heads/{BRANCH}":
            return Verdict(REHEARSE, [
                f"a manual run on {trigger.ref or '?'} with "
                f"dry_run={str(trigger.dry_run).lower()}: build, scan and "
                f"audit only"])
        return None
    if trigger.kind == "local":
        return None
    return Verdict(REFUSE, [f"unknown trigger {trigger.kind!r}"])


def decide(sha: str, main_sha: str, required: list, runs: list,
           check_runs: list, trigger: Trigger, alerts: list = ()) -> Verdict:
    """`runs` is the Actions runs API's list for the commit; `check_runs`
    the check-runs API's latest list for it; `alerts` the open code
    scanning alerts on `BRANCH`."""
    early = _trigger_verdict(trigger)
    if early is not None:
        return early
    if sha != main_sha:
        return Verdict(SUPERSEDED, [
            f"{sha[:12]} is not {BRANCH}'s tip ({main_sha[:12]})"])

    failed, pending = [], []
    # Whether anything unfinished will wake deploy-demo.yml when it ends:
    # only a push run on `BRANCH` of a required workflow does, since those
    # are exactly the workflows its `workflow_run` trigger lists.
    wakes = False
    required_paths = {wf.path for wf in required}
    for wf in required:
        mine = [r for r in runs
                if r.get("path") == wf.path and r.get("event") == "push"
                and r.get("head_branch") == BRANCH]
        if not mine:
            pending.append(f"{wf.name}: no push run yet")
            wakes = True
            continue
        run = max(mine, key=lambda r: r.get("id", 0))
        if run.get("status") != "completed":
            pending.append(f"{wf.name}: {run.get('status')}")
            wakes = True
        elif run.get("conclusion") != "success":
            failed.append(f"{wf.name}: {run.get('conclusion')}")

    suites = {r.get("check_suite_id"): r for r in runs}
    counted = 0
    for check in check_runs:
        run = suites.get((check.get("check_suite") or {}).get("id"))
        if run is not None and (run.get("path") in UNCOUNTED_WORKFLOWS
                                or run.get("event") in IGNORED_EVENTS):
            continue
        counted += 1
        if run is not None:
            where = f"{run.get('name')} ({run.get('event')})"
        else:  # a check from an app other than Actions still counts
            where = (check.get("app") or {}).get("slug", "?")
        label = f"{check.get('name')} in {where}"
        if check.get("status") != "completed":
            pending.append(f"{label}: {check.get('status')}")
            if (run is not None and run.get("event") == "push"
                    and run.get("head_branch") == BRANCH
                    and run.get("path") in required_paths):
                wakes = True
        elif check.get("conclusion") not in PASSED:
            failed.append(f"{label}: {check.get('conclusion')}")

    for alert in alerts:
        rule = alert.get("rule") or {}
        level = rule.get("security_severity_level")
        if (alert.get("state", "open") != "open"
                or level not in BLOCKING_SEVERITIES):
            continue
        where = (alert.get("most_recent_instance") or {}).get("location") or {}
        failed.append(f"code scanning #{alert.get('number')}: {rule.get('id')} "
                      f"({level}) at {where.get('path', '?')}:"
                      f"{where.get('start_line', '?')}")

    if failed:
        return Verdict(REFUSE, failed)
    if pending:
        return Verdict(WAIT, pending, stranded=not wakes)
    return Verdict(DEPLOY, [
        f"{len(required)} workflows and {counted} check runs on "
        f"{sha[:12]}, every one passed",
        f"no open code scanning alert of high or critical severity on "
        f"{BRANCH} ({len(alerts)} open in all)"])


# ---------------------------------------------------------------------------
# ---- GitHub's record ------------------------------------------------------
# ---------------------------------------------------------------------------

def _get(url: str, token: str) -> dict:
    if not url.startswith("https://"):
        raise GateError(f"refusing a non-https API address: {url}")
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "venastine-deploy-gate",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - https only, checked above
            return json.loads(resp.read().decode("utf-8"))
    except OSError as exc:
        # The URL carries no secret; the token is only in the header.
        raise GateError(f"GitHub API {url}: {exc}") from None


def _pages(url: str, key, token: str) -> list:
    """Every page of a list endpoint; `key` names the list in an answer
    that wraps it, and None means the answer is the list."""
    out, page = [], 1
    while True:
        sep = "&" if "?" in url else "?"
        answer = _get(f"{url}{sep}per_page=100&page={page}", token)
        batch = answer if key is None else answer.get(key, [])
        out.extend(batch)
        if len(batch) < 100:
            return out
        page += 1


def fetch_tip(repo: str, token: str, api: str = API) -> str:
    return _get(f"{api}/repos/{repo}/git/ref/heads/{BRANCH}",
                token)["object"]["sha"]


def fetch_record(repo: str, sha: str, token: str, api: str = API) -> tuple:
    """(the commit's runs, its latest check runs). GitHub answers 422 for a
    commit it has never seen, which is why the tip is asked about first."""
    base = f"{api}/repos/{repo}"
    quoted = urllib.parse.quote(sha)
    runs = _pages(f"{base}/actions/runs?head_sha={quoted}",
                  "workflow_runs", token)
    checks = _pages(f"{base}/commits/{quoted}/check-runs?filter=latest",
                    "check_runs", token)
    return runs, checks


def fetch_alerts(repo: str, token: str, api: str = API) -> list:
    """The open code scanning alerts on `BRANCH`. Unreadable is a stop, not
    an empty list: a repository with code scanning off, or a token without
    `security-events: read`, answers 403 or 404, and either would otherwise
    read as "no alerts"."""
    try:
        return _pages(f"{api}/repos/{repo}/code-scanning/alerts"
                      f"?ref=refs/heads/{BRANCH}&state=open", None, token)
    except GateError as exc:
        raise GateError(f"the code scanning alerts on {BRANCH} could not be "
                        f"read, so nothing may deploy: {exc}") from None


def evaluate(trigger: Trigger, sha: str, token: str, api: str = API,
             workflow_dir: Path = WORKFLOW_DIR) -> Verdict:
    """The verdict for `sha`, asking GitHub only what is left to ask."""
    early = _trigger_verdict(trigger)
    if early is not None:
        return early
    required = required_workflows(workflow_dir)
    main_sha = fetch_tip(trigger.repository, token, api)
    if sha != main_sha:
        return decide(sha, main_sha, required, [], [], trigger)
    runs, checks = fetch_record(trigger.repository, sha, token, api)
    alerts = fetch_alerts(trigger.repository, token, api)
    return decide(sha, main_sha, required, runs, checks, trigger,
                  alerts=alerts)


def _report(verdict: Verdict, sha: str) -> None:
    lines = [f"deploy gate: {verdict.verdict} for {sha[:12]}",
             *[f"  - {r}" for r in verdict.reasons]]
    print("\n".join(lines))
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"verdict={verdict.verdict}\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### Deploy gate: {verdict.verdict}\n\n"
                    + "".join(f"- {r}\n" for r in verdict.reasons) + "\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", required=True, help="OWNER/NAME")
    parser.add_argument("--sha", required=True)
    parser.add_argument("--trigger", required=True,
                        choices=("workflow_run", "workflow_dispatch", "local"))
    parser.add_argument("--run-event", default="")
    parser.add_argument("--head-branch", default="")
    parser.add_argument("--head-repo", default="")
    parser.add_argument("--ref", default="")
    parser.add_argument("--dry-run", default="false",
                        help="the dispatch input, true or false")
    parser.add_argument("--linger", type=float, default=0.0,
                        help="seconds to keep asking while the only runs "
                             "still going will not wake the deploy again")
    args = parser.parse_args(argv)
    trigger = Trigger(args.trigger, args.repo, args.run_event,
                      args.head_branch, args.head_repo, args.ref,
                      args.dry_run.strip().lower() == "true")
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN", "")
    api = os.environ.get("GITHUB_API_URL", API)
    try:
        if not token and _trigger_verdict(trigger) is None:
            raise GateError("no GITHUB_TOKEN or GH_TOKEN to read the checks with")
        deadline = _clock() + args.linger
        verdict = evaluate(trigger, args.sha, token, api)
        while (verdict.verdict == WAIT and verdict.stranded
               and _clock() + LINGER_POLL_S <= deadline):
            print(f"deploy gate: waiting on runs that will not wake this "
                  f"workflow ({'; '.join(verdict.reasons)}); asking again "
                  f"in {LINGER_POLL_S}s", flush=True)
            _sleep(LINGER_POLL_S)
            verdict = evaluate(trigger, args.sha, token, api)
    except GateError as exc:
        print(f"deploy gate: {exc}", file=sys.stderr)
        return 2
    if verdict.verdict == WAIT and verdict.stranded:
        verdict.reasons.append(
            "nothing still running will wake deploy-demo.yml again: once it "
            "finishes, run the workflow by hand on main")
    _report(verdict, args.sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
