# flow-actions

What the `flow` label does, shared by all my projects. Putting `flow` on an issue has Claude build it, open a pull
request and review that. A change on `main` here applies to every project's next run.

| Action | Does |
|---|---|
| `start` | Checks out the issue's branch, `issue-N`, or starts it |
| `build` | Sonnet builds the issue, or fixes what the review and CI found, and there has to be a pull request at the end |
| `review` | Opus reviews the pull request. The check is red on "Needs changes" |

With the `flow-autofix` label next to `flow`, the first "Needs changes" starts one fix by itself. Putting `flow` on again
allows one more.

This repo is public because a public project can't use a private repo's actions. It holds no secrets.

## In a project

It needs the Claude GitHub App, the `CLAUDE_CODE_OAUTH_TOKEN` secret and the two files below. The names of the files,
the `Review the pull request` job and the `Autofix #N` runs have to stay as they are: the review and the
[flow board](https://github.com/mcosgriff/claude-flow) look for them.

`.github/workflows/flow-build.yml`, with the project's own runner, setup steps, tools and instructions:

```yaml
name: Flow build
run-name: "${{ inputs.issue && format('Autofix #{0}', inputs.issue) || github.event.issue.title }}"

# The flow label builds an issue. With flow-autofix too, the first review that needs changes starts this again.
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
    steps:
      - uses: mcosgriff/flow-actions/start@main
      - run: uv sync --locked
      - uses: mcosgriff/flow-actions/build@main
        with:
          claude-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
          tools: Bash(uv:*)
          instructions: |
            - Follow CLAUDE.md. uv is installed. Add tests, and before you finish run `uv run pytest`.
```

`.github/workflows/flow-review.yml`, where only the runner differs:

```yaml
name: Flow review

# Claude reviews the pull requests that flow-build.yml opens. How is in mcosgriff/flow-actions.
# Claude's action refuses to run unless this file is the same as the one on main.

on:
  pull_request:
    types: [opened, synchronize]

concurrency:
  group: flow-review-${{ github.event.pull_request.number }}
  cancel-in-progress: true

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
      startsWith(github.head_ref, 'issue-') &&
      github.event.pull_request.head.repo.full_name == github.repository
    runs-on: [self-hosted, linux, pool]
    timeout-minutes: 30
    steps:
      - uses: mcosgriff/flow-actions/review@main
        with:
          claude-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

A project that only allows pinned actions uses a commit's full SHA instead of `main`, and Dependabot proposes the updates.

## Test

`./test.py` runs the shell steps with a stand-in for GitHub.
