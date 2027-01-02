#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml"]
# ///
"""Runs the actions' own shell steps, flow-read, flow-describe, flow-model and flow-next with a stand-in for gh. Needs bash, git and jq.
Claude and GitHub aren't called."""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ACTIONS = {name: yaml.safe_load((HERE / name / "action.yml").read_text()) for name in ("start", "build", "review", "fix", "after", "ci")}
GH = '''#!/usr/bin/env python3
import os, subprocess, sys
a, d = sys.argv, os.environ["D"]
if "-X" in a:
    open(d + "/sent", "a").write(" ".join(a[1:]) + "\\n")
    sys.exit()
path = next((x for x in a if x.startswith("repos/")), "pr-list")
name = next(n for n in ("logs", "/jobs", "flow-build.yml/runs?", "flow-review.yml/runs?", "/runs?", "/events", "/comments",
                       "/branches/", "/pulls/", "/pulls?", "pr-list", "/issues/") if n in path)
file = f"{d}/{name.strip('/?').replace('.yml/runs', '')}.json"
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
        "GITHUB_REPOSITORY_OWNER": "me", "RUNNER_TEMP": str(d), "GITHUB_ENV": str(d / "env"), "GITHUB_STEP_SUMMARY": str(d / "summary"),
        "GITHUB_OUTPUT": str(d / "output"), "GITHUB_RUN_ID": "1", "HERE": str(HERE / action), "WAIT": "0", **(env or {})})
    sent = (d / "sent").read_text() if (d / "sent").exists() else ""
    return done.returncode, done.stdout + "".join((d / f).read_text() for f in ("env", "output") if (d / f).exists()), sent


def ci_runs(*conclusions):
    """CI's runs on a commit, oldest first, and Flow review's, which never counts."""
    return {"workflow_runs": [{"name": w, "workflow_id": w, "created_at": f"{i}", "conclusion": c}
                              for i, (w, c) in enumerate((*conclusions, ("Flow review", "failure")))]}


def fix_runs(fixes):
    """Flow build's runs, from (title, time) or (title, time, status)."""
    return {"workflow_runs": [{"id": 100 + i, "display_title": n, "created_at": f"2026-01-01T{t}:00Z", "status": (*s, "completed")[0]}
                              for i, (n, t, *s) in enumerate(fixes)]}


def review(said, labels=("flow", "flow-autofix"), on=("10:00",), fixes=(), by="claude[bot]", branch="issue-90", asked=(), ci=()):
    at = "2026-01-01T{}:00Z".format
    return run("review", "Ready to merge?", comments=[{"user": {"login": by}, "created_at": at("12:00"), "body": said}]
               + [{"user": {"login": w}, "created_at": at(t), "body": b} for w, t, b in asked],
               runs=ci_runs(*ci), issues={"labels": [{"name": n} for n in labels]},
               events=[{"event": "labeled", "label": {"name": "flow"}, "created_at": at(t)} for t in on]
               + [{"event": "labeled", "label": {"name": "bug"}, "created_at": at("23:00")}, {"event": "closed"}],
               flow_build=fix_runs(fixes),
               env={"PR": "7", "BRANCH": branch, "SHA": "aaa", "MAIN": "main", "STARTED": at("11:59")})


# the model and effort: empty is as it always was, and nothing but a name or a known effort reaches Claude's arguments
for action, step, own in (("build", "Which model?", "sonnet"), ("review", "What Claude is asked", "opus")):
    for model, effort, args, warned in (
        ("", "", f"--model {own}", 0),
        ("haiku", "xhigh", "--model haiku --effort xhigh", 0),
        ("claude-opus-4-1", "", "--model claude-opus-4-1", 0),
        ("", "max", f"--model {own} --effort max", 0),
        ("opus --allowedTools Bash", "high", f"--model {own} --effort high", 1),
        ("--verbose", "default", f"--model {own}", 2),
        ("opus\nEND_OF_ARGS", "low\nx=y", f"--model {own}", 2),
    ):
        code, out, _ = run(action, step, env={"MODEL": model, "EFFORT": effort, "PR": "7"})
        lines = [line.removeprefix("args=") for line in out.splitlines()]
        assert code == 0 and lines.count(args) == 2 and out.count("::warning::") == warned, out  # in the log and the output
        assert "END_OF_ARGS\nx" not in out and (action == "build" or '--allowedTools "Read,' in out), out

# the verdict
GOING = "api -X DELETE repos/me/app/issues/7/labels/flow-waiting --silent\n"
WAITING = "issues/7/labels --silent -f labels[]=flow-waiting"
assert review("Ready to merge\n\nAll good")[::2] == (0, GOING)
for said, by in (("Looks fine", "claude[bot]"), ("Ready to merge", "someone")):
    code, out, sent = review(said, by=by)
    assert code == 1 and "twice without a verdict" in out and WAITING in sent and "Re-run its check" in sent and "`/fix`" not in sent
# the automatic fix: only with both labels, and up to 3 since the flow label went on or the owner commented /fix
sent_back = lambda sent: "flow-build.yml/dispatches -f ref=main -f inputs[issue]=90" in sent and "Waiting" not in sent
three = [("Autofix #90", t) for t in ("10:10", "10:20", "10:30")]
code, out, sent = review("**Needs changes**: a bug")
assert code == 1 and sent_back(sent) and GOING in sent, out
for more in ({"fixes": three[:2]}, {"fixes": [("Autofix #9", "11:00")] * 3}, {"on": ("10:00", "11:30"), "fixes": three},
             {"asked": [("me", "11:30", "/fix the title too")], "fixes": three},
             {"asked": [("me", "10:15", "/fix")], "fixes": three}):
    code, out, sent = review("Needs changes", **more)
    assert code == 1 and sent_back(sent), (more, out)
for more in ({"labels": ["flow"]}, {"labels": ["flow-autofix"]}, {"labels": []}, {"fixes": three},
             *({"asked": [(who, "11:30", text)], "fixes": three} for who, text in (
                 ("stranger", "/fix"), ("me", "/fixture"), ("me", "try /fix")))):
    code, out, sent = review("Needs changes", **more)
    assert code == 1 and "repos/me/app/issues/7/comments" in sent and "**Waiting for you.**" in sent and WAITING in sent, (more, out)
    assert "`/fix`" in sent and "dispatches" not in sent, (more, sent)
# a session's own pull request has no issue to send back, whatever its branch is called
for branch in ("feat/x", "issue-90-more", "issue-"):
    code, out, sent = review("Needs changes", branch=branch)
    assert code == 1 and "waiting for the owner" in out and not sent, (branch, out)
    assert review("Ready to merge", branch=branch, ci=[("CI", "failure")])[::2] == (0, GOING)
# a fix that hasn't started yet will read this review too; one that's under way may have read the comments already
for status in ("queued", "pending"):
    code, out, sent = review("Needs changes", fixes=[("Autofix #90", "11:00", status)])
    assert code == 1 and not sent, (status, out)
assert sent_back(review("Needs changes", fixes=[("Autofix #90", "11:00", "in_progress")])[2])
# ready, but CI has failed already: the same fix, with the same count. A check that passed when it ran again is fine
code, out, sent = review("Ready to merge", ci=[("CI", "failure"), ("Lint", "success")])
assert code == 0 and sent_back(sent), out
for ci in ([("CI", "failure"), ("CI", "success")], [("CI", None)], [("CI", "cancelled")]):
    assert review("Ready to merge", ci=ci)[::2] == (0, GOING), ci
for more in ({"fixes": three}, {"labels": ["flow"]}):
    code, out, sent = review("Ready to merge", ci=[("CI", "timed_out")], **more)
    assert code == 0 and "CI" in sent and WAITING in sent and "dispatches" not in sent, (more, out)

# a review without a verdict is tried once more, with the same words
steps = ACTIONS["review"]["runs"]["steps"]
tries = [s for s in steps if "claude-code-action" in s.get("uses", "")]
assert len(tries) == 2 and tries[0]["with"] == tries[1]["with"] and all(s["continue-on-error"] for s in tries)
assert tries[1]["if"] == "steps.first.outputs.verdict == ''"
for said, verdict in (("Needs changes: x", "Needs changes"), ("Hm", "")):
    out = run("review", "Is there a verdict?", env={"PR": "7", "STARTED": "2026-01-01T11:59:00Z"}, comments=[
        {"user": {"login": "claude[bot]"}, "created_at": "2026-01-01T12:00:00Z", "body": said}])[1]
    assert f"verdict={verdict}\n" in out, out
asked = run("review", "What Claude is asked", env={"PR": "7"})[1]
assert "pull request #7 of me/app." in asked and "`flow-read N`" in asked and "\n--model opus\n" in asked, asked


def newest(curl):
    """Installs Claude Code with a stand-in for curl, which writes the installer to its last argument."""
    home = Path(tempfile.mkdtemp())
    (home / "curl").write_text("#!/usr/bin/env bash\n" + curl)
    (home / "curl").chmod(0o755)
    return home, *run("build", "Install the newest Claude Code", env={"HOME": str(home), "PATH": f"{home}:{os.environ['PATH']}"})[:2]


INSTALLER = """cat > "${@: -1}" <<'END'
[ "$1" = latest ] && mkdir -p "$HOME/.local/bin" && printf '#!/bin/sh\\necho 9.9.9' > "$HOME/.local/bin/claude" && chmod +x "$HOME/.local/bin/claude"
END"""
home, code, out = newest(INSTALLER)
assert code == 0 and "Claude Code 9.9.9" in out and f"path={home}/.local/bin/claude\n" in out, out
home, code, out = newest("exit 22")
assert code == 0 and "::warning::" in out and "path=" not in out, out  # the action's own version then
for name in ("build", "review"):
    steps = ACTIONS[name]["runs"]["steps"]
    claudes = [s for s in steps if s.get("uses", "").startswith("anthropics/claude-code-action@")]
    assert claudes and all(s["with"]["path_to_claude_code_executable"] == "${{ steps.claude.outputs.path }}" for s in claudes), name
    assert next(i for i, s in enumerate(steps) if s.get("id") == "claude") < steps.index(claudes[0]), name


def reviewed(conclusion="success", status="completed", at="11:00"):
    return {"workflow_runs": [{"id": 55, "status": status, "conclusion": conclusion, "run_started_at": f"2026-01-01T{at}:00Z"},
                              {"id": 56, "status": "completed", "conclusion": "skipped", "run_started_at": "2026-01-01T23:00:00Z"}]}


def later(action, env, labels=("flow", "flow-autofix"), head="aaa", runs=(), ci=(("CI", "failure"),), flow_review=None, said=()):
    return run(action, "What now?", env={"MAIN": "main", **env}, comments=[
        {"user": {"login": "github-actions[bot]"}, "created_at": "2026-01-01T12:00:00Z", "body": b} for b in said],
        pulls=[{"number": 7, "head": {"sha": head}}] if head else [], issues={"labels": [{"name": n} for n in labels]},
        events=[{"event": "labeled", "label": {"name": "flow"}, "created_at": "2026-01-01T10:00:00Z"}],
        flow_build=fix_runs(runs), flow_review=flow_review or reviewed(), runs=ci_runs(*ci),
        jobs={"jobs": [{"name": "Build the issue", "completed_at": "2026-01-01T12:00:00Z"}, {"name": "After", "completed_at": None}]})


# CI fails after "Ready to merge": a fix, once, for the commit that's still the last one
ci = lambda branch="issue-90", **more: later("ci", {"BRANCH": branch, "SHA": "aaa"}, **more)
code, out, sent = ci()
assert code == 0 and sent_back(sent), out
for more in ({"head": "bbb"}, {"head": ""}, {"branch": "feat/x"}, {"ci": [("CI", "failure"), ("CI", "success")]},
             {"flow_review": reviewed("failure")}, {"flow_review": reviewed(None, "in_progress")},
             {"flow_review": {"workflow_runs": []}}, {"runs": [("Autofix #90", "11:30", "queued")]}):
    code, out, sent = ci(**more)
    assert code == 0 and not sent, (more, out)
code, out, sent = ci(runs=three)
assert code == 0 and "after 3 fixes" in sent and WAITING in sent and "dispatches" not in sent, out
body = re.search(r"body=(.*)", sent)[1]
assert "body=" not in ci(runs=three, said=[body])[2]  # a second CI run that fails says nothing new
assert WAITING in ci(labels=["flow"])[2]

# a fix that pushed nothing: the review reads the answer, unless it's on its way or has been since
after = lambda result="success", retry="", **more: later("after", {"ISSUE": "90", "RESULT": result, "RETRY": retry}, **more)
RERUN = "api -X POST repos/me/app/actions/runs/55/rerun --silent\n"
assert after(flow_review=reviewed("failure"))[::2] == (0, RERUN)
for more in ({"head": ""}, {"flow_review": {"workflow_runs": []}}, {"flow_review": reviewed(None, "in_progress")},
             {"flow_review": reviewed("failure", at="12:30")}, {"ci": [("CI", "success")]}):
    for result in ("success", "failure")[:1 if "ci" in more else 2]:
        code, out, sent = after(result, **more)
        assert code == 0 and not sent, (more, result, out)
# the review was happy, so only CI is left: another review wouldn't help
code, out, sent = after()
assert code == 0 and "pushed nothing" in sent and WAITING in sent and "rerun" not in sent, out
# a fix that broke off: once more, whatever the count, and then it waits
for result in ("failure", "cancelled"):
    code, out, sent = after(result, runs=three)
    assert code == 0 and sent_back(sent) and "inputs[retry]=true" in sent, out
    code, out, sent = after(result, retry="true")
    assert code == 0 and "broke off twice" in sent and WAITING in sent and "dispatches" not in sent, out
assert not after("failure", runs=[("Autofix #90", "11:30", "pending")])[2]
code, out, sent = after("failure", labels=[])
assert WAITING in sent and "dispatches" not in sent, out


def fix(ref="issue-90", state="open", repo="me/app"):
    return run("fix", "Send it back", pulls={"state": state, "head": {"ref": ref, "repo": {"full_name": repo}}},
               env={"PR": "7", "COMMENT": "55", "MAIN": "main"})


# /fix: only an open pull request that flow built, and the comment gets a reaction
code, out, sent = fix()
assert code == 0 and sent_back(sent) and "issues/comments/55/reactions -f content=eyes" in sent and GOING in sent, out
for more in ({"ref": "feat/x"}, {"ref": "issue-90-more"}, {"state": "closed"}, {"repo": "stranger/app"}):
    code, out, sent = fix(**more)
    assert code == 1 and not sent, (more, out)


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
build = next(s["with"]["claude_args"] for s in ACTIONS["build"]["runs"]["steps"] if "claude-code-action" in s.get("uses", ""))
for name, args in (("build", build), ("review", asked)):
    allowed, denied = args.split("--disallowedTools")
    assert "Bash(flow-read:*)" in allowed and "flow-next" not in allowed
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

# of a failed step all that matters, and none of the noise after it; and of a run that's still going too
def failures(log, **run_is):
    jobs = {"jobs": [{"id": 3, "name": "unit", "conclusion": "failure"}, {"id": 4, "name": "web", "conclusion": None}]}
    code, out, _sent = run("build", step, cwd=repo, env={"BRANCH": "issue-5"}, jobs=jobs,
                           runs={"workflow_runs": [{"id": 1, "name": "CI", **run_is}]},
                           logs="\n".join("2026-01-01T10:00:00.1234567Z " + x for x in log))
    assert code == 0, out
    return (repo / ".git/ci-failures.txt").read_text()


noise = [f"db | error {i}" for i in range(900)]
log = ["##[group]Run setup", "all well", "##[group]Run check", "expects 5:10 AM", "##[endgroup]", "\x1b[31mFAIL: early\x1b[0m",
       *(f"line {i}" for i in range(500)), "false", "##[error]Process completed with exit code 1.",
       "##[group]Run docker compose logs", *noise]
for run_is in ({"conclusion": "failure", "status": "completed"}, {"conclusion": None, "status": "in_progress"},
               {"conclusion": None, "status": "queued"}):
    text = failures(log, **run_is)
    assert text.startswith("== unit") and "== web" not in text
    for line in ("##[group]Run check", "expects 5:10 AM", "FAIL: early", "line 499", "false", "##[error]Process"):
        assert f"\n{line}" in text, (line, text)
    assert "all well" not in text and "db | error" not in text and "line 200\n" not in text, text
short = failures(["##[group]Run a", "why a", "##[error]a", "##[group]Run b", "fine", "##[group]Run c", "why c", "##[error]c"],
                 conclusion="failure")
assert "why a" in short and "why c" in short and "fine" not in short, short
assert "db | error 899" in failures(noise, conclusion="failure")  # no error line, such as a lost runner: the end
assert not failures(log, conclusion="success", status="completed")


def describe(text, *args, pulls=({"number": 7},)):
    """flow-describe's exit code and what it sent."""
    d = Path(tempfile.mkdtemp())
    (d / "pulls.json").write_text(json.dumps(pulls))
    (d / "gh").write_text('''#!/usr/bin/env python3
import os, subprocess, sys
a, d = sys.argv, os.environ["D"]
if "-X" in a:
    sys.exit(open(d + "/sent", "a").write(" ".join(a[1:]) + "\\n") and 0)
assert "head=me:issue-5" in a[2] and "state=open" in a[2], a
sys.exit(subprocess.run(["jq", "-r", a[a.index("--jq") + 1], d + "/pulls.json"]).returncode)
''')
    (d / "gh").chmod(0o755)
    done = subprocess.run([HERE / "bin/flow-describe", *args], cwd=d, input=text, text=True, capture_output=True, env={
        **os.environ, "PATH": f"{d}:{os.environ['PATH']}", "D": str(d), "GITHUB_REPOSITORY": "me/app",
        "GITHUB_REPOSITORY_OWNER": "me", "BRANCH": "issue-5"})
    return done.returncode, (d / "sent").read_text() if (d / "sent").exists() else ""


# flow-describe: only the text, and only of this branch's own pull request
assert describe("New `text`\n\n$HOME\n") == (0, "api -X PATCH repos/me/app/pulls/7 -f body=New `text`\n\n$HOME --silent\n")
assert describe("New", pulls=()) == (1, "")
assert describe("") == describe("New", "8") == (2, "")
assert "Bash(flow-describe:*)" in build and "Bash(gh pr edit" not in build

# whether a fix pushed anything, so whether a new review starts
for now, pushed in (("aaa", "false"), ("bbb", "true")):
    out = run("build", "Was anything pushed?", env={"BRANCH": "issue-5", "BEFORE": "aaa"}, branches={"commit": {"sha": now}})[1]
    assert f"pushed={pushed}\n" in out, out
assert run("build", "Note the last commit", cwd=repo)[1] == f"BEFORE={git('rev-parse', 'HEAD')}\n"

for found, code in (([{"url": "https://x/1"}], 0), ([], 1)):
    assert run("build", "There is a pull request", env={"BRANCH": "issue-5"}, pr_list=found)[0] == code

# the README's example files are valid, and give each action what it asks for
examples = [yaml.safe_load(e) for e in re.findall(r"```yaml\n(.*?)```", (HERE / "README.md").read_text(), re.S)]
used = {s["uses"].split("/")[2].split("@")[0]: s.get("with", {}) for e in examples for j in e["jobs"].values()
        for s in j["steps"] if s.get("uses", "").startswith("mcosgriff/flow-actions/")}
assert used.keys() == ACTIONS.keys()
for name, given in used.items():
    needs = {i for i, about in (ACTIONS[name].get("inputs") or {}).items() if about.get("required")}
    assert needs <= given.keys(), (name, needs, given)

# a project that only allows pinned actions checks the ones in here too, and every shell step has to name its shell
for name, action in ACTIONS.items():
    for s in action["runs"]["steps"]:
        assert re.search(r"@[0-9a-f]{40}$", s["uses"]) if "uses" in s else s["shell"] == "bash", (name, s)
print("ok")
