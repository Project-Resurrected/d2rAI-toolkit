# Lane: <issue number and short title>

Read `AGENTS.md` and follow the toolkit at the `toolkit.version` pin (`D2R_TOOLKIT`). Lane: `<lane-name>`.

## Goal
<One outcome and why it matters.>

## Read
<Issue including relevant comments; exact paths, applicable skills and evidence.>

## Scope
<Allowed files, or directories ending in `/` (no wildcards); nothing else.>

## Findings
<Verified cause and evidence; separate hypotheses and ruled-out approaches. For RE, name the image/build and addresses, verified per d2r-engine.>

## Constraints
<Only task-specific requirements, exceptions and prohibited approaches. Game needed: yes/no; named checks.>

## Acceptance
<Concrete behavior, check commands, expected output, evidence and extra deliverables.>

Quiet: `git fetch -q`, `git diff --stat`, `check_public.py --quiet`, build errors only.

Git, slot, safety, test and reporting rules are in the agent contract and required skills; do not repeat them. If the issue is a complete specification, cite it. Never omit required acceptance evidence.

With an issue manifest, run preflight before work and verify-lane at delivery (toolkit docs/context-tooling.md).
