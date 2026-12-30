#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml"]
# ///
"""Runs the actions' own shell steps and flow-read with a stand-in for gh. Needs bash, git and jq. Claude and GitHub aren't called."""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ACTIONS = {name: yaml.safe_load((HERE / name / "action.yml").read_text()) for name in ("start", "build", "review")}
GH = '''#!/usr/bin/env python3
import os, subprocess, sys
a, d = sys.argv, os.environ["D"]
if "-X" in a:
    open(d + "/sent", "a").write(" ".join(a[1:]) + "\\n")
    sys.exit()
path = next((x for x in a if x.startswith("repos/")), "pr-list")
name = next(n for n in ("logs", "/jobs", "/runs?", "/events", "/comments", "pr-list", "/issues/") if n in path)
file = f"{d}/{name.strip('/?')}.json"
if "--jq" not in a:
    sys.exit(print(open(file).read()))
sys.exit(subprocess.run(["jq", "-r", a[a.index("--jq") + 1], file]).returncode)
'''


def run(action, step, cwd=None, env=None, **answers):
    """A step's exit code, output, and what it sent to GitHub."""
    script = next(s["run"] for s in ACTIONS[action]["runs"]["steps"] if s.get("name") == step)
    d = Path(tempfile.mkdtemp())
    (d / "gh").write_text(GH)
    (d / "gh").chmod(0o755)
    for name, answer in answers.items():
        (d / f"{name.replace('_', '-')}.json").write_text(answer if isinstance(answer, str) else json.dumps(answer))
    done = subprocess.run(["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", script], cwd=cwd or d, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={
        **os.environ, "PATH": f"{d}:{os.environ['PATH']}", "D": str(d), "GITHUB_REPOSITORY": "me/app",
        "RUNNER_TEMP": str(d), "GITHUB_ENV": str(d / "env"), "GITHUB_STEP_SUMMARY": str(d / "summary"), **(env or {})})
    sent = (d / "sent").read_text() if (d / "sent").exists() else ""
    return done.returncode, done.stdout + ((d / "env").read_text() if (d / "env").exists() else ""), sent


def review(said, labels=("flow", "flow-autofix"), on=("10:00",), fixes=(), by="claude[bot]", branch="issue-90"):
    at = "2026-01-01T{}:00Z".format
    return run("review", "Ready to merge?", comments=[{"user": {"login": by}, "created_at": at("12:00"), "body": said}],
               issues={"labels": [{"name": n} for n in labels]},
               events=[{"event": "labeled", "label": {"name": "flow"}, "created_at": at(t)} for t in on]
               + [{"event": "labeled", "label": {"name": "bug"}, "created_at": at("23:00")}, {"event": "closed"}],
               runs={"workflow_runs": [{"display_title": n, "created_at": at(t)} for n, t in fixes]},
               env={"PR": "7", "BRANCH": branch, "MAIN": "main", "STARTED": at("11:59")})


# the verdict
assert review("Ready to merge\n\nAll good") [::2] == (0, "")
for said, by in (("Looks fine", "claude[bot]"), ("Ready to merge", "someone")):
    code, out, sent = review(said, by=by)
    assert code == 1 and "didn't finish with a verdict" in out and not sent
# the automatic fix: only with both labels, and once for each time the flow label went on
code, out, sent = review("**Needs changes**: a bug")
assert code == 1 and "flow-build.yml/dispatches -f ref=main -f inputs[issue]=90" in sent, out
assert review("Needs changes", fixes=[("Autofix #9", "11:00")])[2]
assert review("Needs changes", on=("10:00", "11:30"), fixes=[("Autofix #90", "11:00")])[2]
for more in ({"labels": ["flow"]}, {"labels": ["flow-autofix"]}, {"labels": []}, {"fixes": [("Autofix #90", "11:00")]}):
    code, out, sent = review("Needs changes", **more)
    assert code == 1 and "waiting for the owner" in out and not sent, (more, out)
# a session's own pull request has no issue to send back, whatever its branch is called
for branch in ("feat/x", "issue-90-more", "issue-"):
    code, out, sent = review("Needs changes", branch=branch)
    assert code == 1 and "waiting for the owner" in out and not sent, (branch, out)
    assert review("Ready to merge", branch=branch)[0] == 0


def read(number="7", issue_by="me", pull=True, open_pulls=()):
    """What flow-read prints when the owner, the bots and a stranger have all written."""
    who = ("me", "claude[bot]", "codecov[bot]", "stranger", "claude")
    say = lambda kind: [{"user": {"login": w}, "created_at": "T", "submitted_at": "T", "state": "COMMENTED", "path": "a.py",
                         "line": 1, "original_line": 1, "body": f"{kind} by {w}."} for w in who]
    links = lambda kind: [{"number": i, "state": "open", "title": f"{kind} by {w}.", "user": {"login": w}}
                          for i, w in enumerate(who)]
    issue = {"number": 7, "title": "The title", "body": "The text", "state": "open", "user": {"login": issue_by},
             "labels": [{"name": "flow"}], **({"pull_request": {}} if pull else {})}
    d = Path(tempfile.mkdtemp())
    for name, answer in {"issues/7": issue, "issues/7/sub_issues": links("sub"), "issues/7/dependencies/blocked_by":
                         links("blocker"), "issues/7/comments": say("comment"), "pulls/7/reviews": say("review"),
                         "pulls/7/comments": say("line"), "pulls": open_pulls}.items():
        (d / (name.replace("/", "_") + ".json")).write_text(json.dumps(answer))
    (d / "gh").write_text('''#!/usr/bin/env python3
import os, subprocess, sys
a = sys.argv
path = next(x for x in a if x.startswith("repos/me/app/")).removeprefix("repos/me/app/").split("?")[0]
file = os.environ["D"] + "/" + path.replace("/", "_") + ".json"
sys.exit(subprocess.run(["jq", "-r", a[a.index("--jq") + 1], file]).returncode)
''')
    (d / "gh").chmod(0o755)
    done = subprocess.run([HERE / "bin/flow-read", number], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={
        **os.environ, "PATH": f"{d}:{os.environ['PATH']}", "D": str(d), "GITHUB_REPOSITORY": "me/app",
        "GITHUB_REPOSITORY_OWNER": "me", "BRANCH": "issue-5"})
    return done.returncode, done.stdout


# flow-read: all of what the owner and the known bots wrote, and nothing of anyone else's
code, out = read()
assert code == 0 and "The title" in out and "The text" in out, out
for kind in ("sub", "blocker", "comment", "review", "line"):
    for who in ("me", "claude[bot]", "codecov[bot]"):
        assert f"{kind} by {who}." in out, (kind, who, out)
    for who in ("stranger", "claude"):
        assert f"{kind} by {who}." not in out, (kind, who, out)
code, out = read(issue_by="stranger", pull=False)
assert code == 0 and "The title" not in out and "The text" not in out and "comment by me." in out, out
assert "review by" not in out and "line by" not in out
assert read("7 --web")[0] == 2
assert read("pr", open_pulls=[{"number": 7}]) == read()
assert read("pr") == (0, "No open pull request for issue-5.\n")
# and gh's own commands, which show it all, are denied
for name in ("build", "review"):
    args = next(s["with"]["claude_args"] for s in ACTIONS[name]["runs"]["steps"] if "claude-code-action" in s.get("uses", ""))
    allowed, denied = args.split("--disallowedTools")
    assert "Bash(flow-read:*)" in allowed
    assert all(f"Bash(gh {c}:*)" in denied for c in ("issue view", "issue list", "pr view", "pr list", "api")), name

# the branch, new and carried on, and what failed in CI on it
repo = Path(tempfile.mkdtemp())
git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo, check=True,
                                capture_output=True, text=True).stdout.strip()
git("init", "-qb", "main")
git("commit", "-q", "--allow-empty", "-m", "x")
for _ in range(2):
    code, out, _sent = run("start", "Start or carry on the branch", cwd=repo, env={"ISSUE": "5"})
    assert code == 0 and "ISSUE=5\nBRANCH=issue-5\n" in out and git("branch", "--show-current") == "issue-5", out
    git("switch", "-q", "main")
assert run("start", "Start or carry on the branch", cwd=repo, env={"ISSUE": ""})[0] == 1

failed = {"workflow_runs": [{"id": 1, "name": "CI", "conclusion": "failure"},
                            {"id": 2, "name": "Flow review", "conclusion": "failure"}]}
step = "Save what failed in CI on this branch"
code, out, _sent = run("build", step, cwd=repo, env={"BRANCH": "issue-5"}, runs=failed, logs="fine\nFAIL test_x",
                       jobs={"jobs": [{"id": 3, "name": "unit", "conclusion": "failure"}]})
assert code == 0 and out.count("== unit") == 1 and "FAIL test_x" in (repo / ".git/ci-failures.txt").read_text(), out
code, out, _sent = run("build", step, cwd=repo, env={"BRANCH": "issue-5"}, runs={"workflow_runs": []})
assert code == 0 and "Nothing failed" in out and not (repo / ".git/ci-failures.txt").read_text()

for found, code in (([{"url": "https://x/1"}], 0), ([], 1)):
    assert run("build", "There is a pull request", env={"BRANCH": "issue-5"}, pr_list=found)[0] == code

# a project that only allows pinned actions checks the ones in here too, and every shell step has to name its shell
for name, action in ACTIONS.items():
    for s in action["runs"]["steps"]:
        assert re.search(r"@[0-9a-f]{40}$", s["uses"]) if "uses" in s else s["shell"] == "bash", (name, s)
print("ok")
