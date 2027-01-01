#!/usr/bin/env python3
"""The comment a pull request gets when its devlog entry looks missing.

Every pull request opened after #394 adds one file saying what was decided
and why: docs/devlog/<GitHub username>/<short-name>.md. The username is the
one that opened it, so an entry always has a person behind it.
docs/CONTRIBUTING.md has the format.

`.github/workflows/devlog.yml` runs this from `main` when a pull request
opens or changes. It comments and never blocks: whether an entry says enough
is a reviewer's call, and this only spares them the obvious cases.

IT HOLDS A TOKEN THAT CAN WRITE TO PULL REQUESTS WHILE IT READS WHAT A
STRANGER WROTE, so three things are load-bearing:

  * It reads the pull request from GitHub's API as data. Nothing of it is
    checked out, imported or run.
  * It repeats nothing of it. The comment and the log are this file's own
    words, plus the opener's username once `USERNAME` has matched it whole.
    A path, a title or a line of an entry could carry a mention, a link, a
    fake notice or a workflow command, so none of them is quoted.
  * It edits only a comment `github-actions[bot]` wrote. Anyone can write
    MARKER in a comment of their own.
"""

import json
import os
import re
import subprocess  # nosec B404 - gh with fixed argument lists, no shell
import sys

MARKER = "<!-- venastine-devlog -->"
AUTHOR = "github-actions[bot]"
FOLDER = "docs/devlog"
HOW = ("https://github.com/YahyaHammad/Venastine-Research-Harness/blob/main/"
       "docs/CONTRIBUTING.md#the-devlog-entry")

#: Pull requests nobody decided anything in, from a program that cannot
#: write an entry. NOT for an agent's app: whoever asked it for the change
#: answers for the change, and writes the entry.
EXEMPT = frozenset({"dependabot[bot]"})

#: GitHub's own rule for a username: letters, digits and inner hyphens, 39 at
#: the most. Matched whole before a name goes into a path or a comment.
USERNAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")

#: Characters that are not spaces, so the count means the same in a language
#: that puts no spaces between words. "Only one sensible way" has 18.
ENOUGH = {"decided": 20, "rejected": 8}

#: Plugins. A change to one is not a change to the harness, so whoever makes
#: it records it in the plugin's own folder, or nowhere (ROADMAP_v4 §166,
#: PN58). Told from the files, not from a label: a label another workflow
#: adds is not there yet when this one looks.
PLUGINS = "plugins/"

FOUND, MISSING, ELSEWHERE, THIN = "found", "missing", "elsewhere", "thin"
PLUGIN = "plugin"


# ---------------------------------------------------------------------------
# What an entry says
# ---------------------------------------------------------------------------

def _without_comments(text):
    """`text` without its <!-- --> parts, which is what the template's hints
    are. By hand, so a file of unclosed openers costs one pass."""
    kept, at = [], 0
    while True:
        start = text.find("<!--", at)
        if start < 0:
            return "".join(kept) + text[at:]
        kept.append(text[at:start])
        end = text.find("-->", start + 4)
        if end < 0:
            return "".join(kept)
        at = end + 3


def _label(line):
    """(label, the rest of the line) when a line opens one of the parts,
    however it is marked: `**Decided:** x`, `## Decided`, `- decided: x`."""
    bare = line.lstrip("#*_->\t ")
    for label, words in (("none", ("no decisions", "no decision")),
                         ("decided", ("decided",)),
                         ("rejected", ("rejected",))):
        for word in words:
            if bare.lower().startswith(word) and not bare[len(word):][:1].isalnum():
                return label, bare[len(word):].lstrip("*_:. ")
    return None, line


def says_enough(text):
    """Whether an entry fills in what the template asks for: both parts, or
    `No decisions`, which the template never says by itself."""
    parts, current = {}, None
    for line in _without_comments(text).splitlines():
        label, rest = _label(line)
        current = label or current
        if current:
            parts[current] = parts.get(current, 0) + len("".join(rest.split()))
    return "none" in parts or all(
        parts.get(label, 0) >= size for label, size in ENOUGH.items())


# ---------------------------------------------------------------------------
# What a pull request adds
# ---------------------------------------------------------------------------

def _added_text(entry):
    """An added file's text from its diff, or None when GitHub sent no diff
    because it is too large to show."""
    patch = entry.get("patch")
    if patch is None:
        return None
    return "\n".join(line[1:] for line in patch.splitlines()
                     if line.startswith("+"))


def _only_plugins(files):
    """Whether every path is under plugins/, both of a renamed file's."""
    paths = [entry.get(key) for entry in files
             for key in ("filename", "previous_filename") if entry.get(key)]
    return bool(paths) and all(path.startswith(PLUGINS) for path in paths)


def verdict(files, login, is_app=False):
    """FOUND, MISSING, ELSEWHERE or THIN for the files a pull request
    changes, or PLUGIN when it changes nothing but plugins. `is_app`: an app
    opened it, so there is no username to hold the folder to and any person's
    folder will do."""
    if _only_plugins(files):
        return PLUGIN
    mine, others = [], 0
    for entry in files:
        parts = entry.get("filename", "").split("/")
        if entry.get("status") != "added" or not parts[-1].endswith(".md"):
            continue
        if parts[:2] != FOLDER.split("/"):
            continue
        whose = parts[2] if len(parts) == 4 else ""
        if USERNAME.fullmatch(whose) if is_app else whose == login:
            mine.append(entry)
        else:
            others += 1
    if not mine:
        return ELSEWHERE if others else MISSING
    texts = [_added_text(entry) for entry in mine]
    return FOUND if any(t is None or says_enough(t) for t in texts) else THIN


# ---------------------------------------------------------------------------
# What is said about it
# ---------------------------------------------------------------------------

_OPENING = {
    MISSING: "This pull request doesn't seem to add a devlog entry yet.",
    ELSEWHERE: "This pull request adds a devlog entry, but not in a folder "
               "named after the GitHub username of the person behind it.",
    THIN: "The devlog entry here might not be descriptive enough yet.",
}

_HELP = """\
Every pull request adds one small file saying what was decided and why, so \
the reason stays with the code. {whose}

`{folder}/{name}/<short-name>.md`

```markdown
# What this pull request does, in a few words

**Decided:** <!-- what you chose, and why -->

**Rejected:** <!-- what else you considered, and why not. "Only one sensible way" is a full answer -->
```

Nothing to decide? Then one line under the title is enough: \
`**No decisions:** the issue said exactly what to change.`

If you're sure the entry is fine as it is, don't worry. This comment never \
blocks a merge, and a reviewer will get back to you. It updates itself when \
you push. [More about the devlog]({how})"""

_DONE = "The devlog entry is here now. Thank you!"
_NOT_NEEDED = ("This pull request only changes a plugin now, so it needs no "
               "devlog entry here.")


def comment(result, login, is_app=False):
    """The whole comment, in this file's own words."""
    if result == FOUND:
        return f"{MARKER}\n{_DONE}"
    if result == PLUGIN:
        return f"{MARKER}\n{_NOT_NEEDED}"
    if is_app:
        name = "<GitHub username>"
        whose = ("An app opened this one, so the entry goes in the folder of "
                 "the person who asked for the change:")
    else:
        if not USERNAME.fullmatch(login):
            raise ValueError("not a GitHub username")
        name = login
        whose = ("Yours goes in a folder named exactly like your GitHub "
                 "username, not your first name:")
    return (f"{MARKER}\n**{_OPENING[result]}**\n\n"
            + _HELP.format(whose=whose, folder=FOLDER, name=name, how=HOW))


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------

def _gh(*args, body=None):
    done = subprocess.run(  # nosec B603 B607 - gh, fixed subcommand, no shell
        ["gh", "api", *args], capture_output=True, text=True, timeout=60,
        check=True, encoding="utf-8",
        input=None if body is None else json.dumps({"body": body}))
    return json.loads(done.stdout)


def _every(path):
    found, page = [], 1
    while True:
        batch = _gh(f"{path}?per_page=100&page={page}")
        found.extend(batch)
        if len(batch) < 100:
            return found
        page += 1


def run(repository, number, login, is_app):
    """Look, and say something only when there is something to say: a first
    comment when the entry is not right, and an edit of that one after."""
    result = verdict(_every(f"repos/{repository}/pulls/{number}/files"),
                     login, is_app)
    ours = [c for c in _every(f"repos/{repository}/issues/{number}/comments")
            if (c.get("user") or {}).get("login") == AUTHOR
            and (c.get("body") or "").startswith(MARKER)]
    body = comment(result, login, is_app)
    if not ours:
        if result not in (FOUND, PLUGIN):
            _gh("--method", "POST", "--input", "-",
                f"repos/{repository}/issues/{number}/comments", body=body)
    elif ours[0]["body"] != body:
        _gh("--method", "PATCH", "--input", "-",
            f"repos/{repository}/issues/comments/{int(ours[0]['id'])}", body=body)
    return result


def main(env=os.environ):
    login, is_app = env["PR_OPENER"], env["PR_OPENER_TYPE"] == "Bot"
    if login in EXEMPT:
        print("Opened by a bot that writes no entries: nothing to check.")
        return 0
    repository, number = env["GITHUB_REPOSITORY"], int(env["PR_NUMBER"])
    if not is_app and not USERNAME.fullmatch(login):
        print("::warning::The opener's name is not a GitHub username.")
        return 0
    try:
        print(f"Devlog entry: {run(repository, number, login, is_app)}")
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        # A contributor cannot fix GitHub's API, so it is not their red cross.
        print(f"::warning::The devlog entry was not checked: {type(exc).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
