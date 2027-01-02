# flow-actions

What the `flow` label does, shared by all my projects. Putting `flow` on an issue has Claude build it, open a pull
request and review that. The features and fixes I open from my own sessions get the same review. A change on `main` here
applies to every project's next run.

| Action | Does |
|---|---|
| `start` | Checks out the issue's branch, `issue-N`, or starts it |
| `build` | Sonnet builds the issue, or fixes what the review and CI found, and there has to be a pull request at the end |
| `review` | Opus reviews the pull request. The check is red on "Needs changes" |
| `after` | After a fix that pushed nothing, has it reviewed again. After one that broke off, tries once more |
| `ci` | When CI fails on a commit that the review is happy with, sends it back to `build` |
| `fix` | Your `/fix` comment on the pull request sends it back to `build` |

With the `flow-autofix` label next to `flow`, "Needs changes" starts a fix by itself, and so does CI that fails after
"Ready to merge": up to 3 fixes, counted together. A fix that pushes nothing is reviewed again, because its answer may
settle it. A review that ends without a verdict and a fix that breaks off are each tried once more. That one try comes
on top of the 3, but counts as one of them for the next.

When it can't go on by itself, the pull request gets a comment that it's waiting for you, and why, and the `flow-waiting`
label. The label goes when a fix starts or a review is happy. All that are waiting, in every project:
[`is:open is:pr label:flow-waiting user:@me`](https://github.com/pulls?q=is%3Aopen+is%3Apr+label%3Aflow-waiting+user%3A%40me).
CI counts only as far as it's GitHub Actions: a check from elsewhere, such as Codecov's, starts no fix. A review that runs
into its job's time limit isn't tried again either: re-run it.

Commenting `/fix` on the pull request sends it back at any time, with or without `flow-autofix`. What you write after it
is read too, such as `/fix and leave out the winterizer`. Any other comment starts nothing. `/fix`, or putting `flow` on
again, starts the count of 3 over; the fix that `/fix` starts is the first of them.

A pull request that `flow` built is reviewed after every push. One of mine is reviewed once, when it's opened or leaves
draft, and only if its title starts with `feat`, `fix`, `refactor` or `perf`. For another review, turn it into a draft and
back. A push after the review shows the check as skipped, not as passed.

Claude reads issues and pull requests with `bin/flow-read`, which leaves out what strangers wrote: on a public project
anyone can comment, and the build can push code. To have `flow` build an issue someone else opened, say in a comment what
to build, or open your own.

A fix gets each step that failed in CI, from its command to its error. It answers every open point, merges `main` only
when the pull request conflicts with it, and corrects the pull request's text with `bin/flow-describe`. It never changes
`.github/workflows`: that stays with me.

Every run installs the newest Claude Code first, so "Sonnet" and "Opus" are the newest ones it knows. If that fails, the run
says so in a warning and uses the version that the pinned `claude-code-action` brings, which may mean older models.

A project can choose the model and effort of each step with variables (Settings, Actions, Variables) that its workflows pass
on, as below: `FLOW_BUILD_MODEL`, `FLOW_BUILD_EFFORT`, `FLOW_FIX_MODEL`, `FLOW_FIX_EFFORT`, `FLOW_REVIEW_MODEL` and
`FLOW_REVIEW_EFFORT`. A model is a short name, such as `opus`, and an effort `low`, `medium`, `high`, `xhigh` or `max`. Without
them, or with a value that can't be right, Sonnet builds and fixes, Opus reviews, and the effort is Claude's own.

This repo is public because a public project can't use a private repo's actions. It holds no secrets.

## In a project

It needs the Claude GitHub App, the `CLAUDE_CODE_OAUTH_TOKEN` secret, the labels `flow`, `flow-autofix` and `flow-waiting`, and
the four files below. The names of the files, the `Build the issue` and `Review the pull request` jobs and the `Autofix #N` runs have to stay as they are: the review and the
[flow board](https://github.com/mcosgriff/claude-flow) look for them.

`.github/workflows/flow-build.yml`, with the project's own runner, setup steps, tools and instructions:

```yaml
name: Flow build
run-name: "${{ inputs.issue && format('Autofix #{0}', inputs.issue) || github.event.issue.title }}"

# The flow label builds an issue. A review that needs changes starts this again (with flow-autofix), and so does /fix.
# What Claude is told and allowed is in mcosgriff/flow-actions; only what's particular to this project is here.

on:
  issues:
    types: [labeled]
  workflow_dispatch:
    inputs:
      issue:
        description: Number of the issue whose pull request needs fixes
        type: number
        required: true
      retry:
        description: Set when the fix before this one broke off, so that it's tried only once more
        type: boolean
        default: false

concurrency:
  group: flow-build-${{ inputs.issue || github.event.issue.number }}
  cancel-in-progress: false

permissions:
  actions: read
  contents: read
  issues: read
  pull-requests: read
  id-token: write

jobs:
  build:
    name: Build the issue
    if: >-
      github.event_name == 'workflow_dispatch' ||
      (github.event.label.name == 'flow' && github.event.sender.login == github.repository_owner)
    runs-on: [self-hosted, linux, pool]
    timeout-minutes: 55 # the App's token lasts an hour
    outputs:
      pushed: ${{ steps.build.outputs.pushed }}
    steps:
      - uses: mcosgriff/flow-actions/start@main
      - run: uv sync --locked
      - uses: mcosgriff/flow-actions/build@main
        id: build
        with:
          claude-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
          # The repo's own variables, if it has them. A run with an issue number is a fix.
          model: ${{ inputs.issue && vars.FLOW_FIX_MODEL || !inputs.issue && vars.FLOW_BUILD_MODEL || '' }}
          effort: ${{ inputs.issue && vars.FLOW_FIX_EFFORT || !inputs.issue && vars.FLOW_BUILD_EFFORT || '' }}
          tools: Bash(uv:*)
          instructions: |
            - Follow CLAUDE.md. uv is installed. Add tests, and before you finish run `uv run pytest`.

  # Only after a fix that pushed nothing. A job of its own, because the one that runs Claude may only read.
  after:
    name: After a fix
    needs: build
    if: "!cancelled() && github.event_name == 'workflow_dispatch' && needs.build.outputs.pushed != 'true'"
    runs-on: [self-hosted, linux, pool]
    timeout-minutes: 5
    permissions:
      actions: write # to start the review or the fix again
      issues: read
      pull-requests: write # to say that it waits
    steps:
      - uses: mcosgriff/flow-actions/after@main
        with:
          result: ${{ needs.build.result }}
```

`.github/workflows/flow-review.yml`, where only the runner differs:

```yaml
name: Flow review

# Claude reviews the pull requests that flow-build.yml opens (issue-N) after every push, and the owner's own features and
# fixes once. For another review of those, turn the pull request into a draft and back. How is in mcosgriff/flow-actions.
# Claude's action refuses to run unless this file is the same as the one on main.

on:
  pull_request:
    types: [opened, synchronize, ready_for_review]

concurrency:
  group: flow-review-${{ github.event.pull_request.number }}
  cancel-in-progress: ${{ startsWith(github.head_ref, 'issue-') }} # a push must not cancel the only review of the others

permissions:
  actions: write # to start the automatic fix
  contents: read
  issues: read
  pull-requests: write
  id-token: write

jobs:
  review:
    name: Review the pull request
    if: >-
      github.event.pull_request.head.repo.full_name == github.repository &&
      !github.event.pull_request.draft &&
      (startsWith(github.head_ref, 'issue-') ||
      (github.event.action != 'synchronize' &&
      github.event.pull_request.user.login == github.repository_owner &&
      (startsWith(github.event.pull_request.title, 'feat') || startsWith(github.event.pull_request.title, 'fix') ||
      startsWith(github.event.pull_request.title, 'refactor') || startsWith(github.event.pull_request.title, 'perf'))))
    runs-on: [self-hosted, linux, pool]
    timeout-minutes: 30
    steps:
      - uses: mcosgriff/flow-actions/review@main
        with:
          claude-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
          model: ${{ vars.FLOW_REVIEW_MODEL }} # the repo's own variables, if it has them
          effort: ${{ vars.FLOW_REVIEW_EFFORT }}
```

`.github/workflows/flow-ci.yml`, with the names of the project's own CI workflows. It works once it's on `main`:

```yaml
name: Flow CI

# When CI fails on a pull request that flow built and the review is happy with, it goes back to be fixed. How is in
# mcosgriff/flow-actions.

on:
  workflow_run:
    workflows: [CI] # every workflow that checks pull requests, except flow's own
    types: [completed]

concurrency:
  group: flow-ci-${{ github.event.workflow_run.head_branch }} # so that two failures don't start two fixes
  cancel-in-progress: false

permissions:
  actions: write # to start the fix
  issues: read
  pull-requests: write # to say that it waits

jobs:
  ci:
    name: Send it back
    if: >-
      (github.event.workflow_run.conclusion == 'failure' || github.event.workflow_run.conclusion == 'timed_out') &&
      github.event.workflow_run.event == 'pull_request' &&
      github.event.workflow_run.head_repository.full_name == github.repository &&
      startsWith(github.event.workflow_run.head_branch, 'issue-')
    runs-on: [self-hosted, linux, pool]
    timeout-minutes: 5
    steps:
      - uses: mcosgriff/flow-actions/ci@main
```

`.github/workflows/flow-fix.yml`, the same in every project: it runs on GitHub's runner, also where the others don't.
It's a file of its own so that a fix waits for a build of the same issue that's still running:

```yaml
name: Flow fix

# The owner's comment /fix on a pull request that flow built sends it back. How is in mcosgriff/flow-actions.

on:
  issue_comment:
    types: [created]

permissions:
  actions: write # to start the fix
  pull-requests: write # to react to the comment

jobs:
  fix:
    name: Send it back
    if: >-
      github.event.issue.pull_request && startsWith(github.event.comment.body, '/fix') &&
      github.event.comment.user.login == github.repository_owner
    runs-on: ubuntu-latest # not thelio: the reaction should come at once, even when CI has every runner
    timeout-minutes: 5
    steps:
      - uses: mcosgriff/flow-actions/fix@main
```

A project that only allows pinned actions uses a commit's full SHA instead of `main`, and Dependabot proposes the updates.

## Test

`./test.py` runs the shell steps, `flow-read`, `flow-describe`, `flow-model` and `flow-next` with a stand-in for GitHub.
