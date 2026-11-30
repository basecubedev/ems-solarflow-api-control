# Canonical Project Agent Rules

This document is the single authoritative, agent-independent rule set for work
on `ems-solarflow-api-control`. `AGENTS.md`, `CLAUDE.md`, Copilot instructions
and tool-specific guidance are entry points or supplements; they MUST NOT carry
a second complete copy of these rules.

These rules apply before planning, editing, reviewing, validating, committing
or reporting project work.

## 1. Instruction precedence and task intent

- Agents MUST follow the current user task and its explicit scope.
- These repository rules are mandatory defaults.
- Agents MUST NOT silently reinterpret or broaden a requested task.
- When requirements conflict, agents MUST identify the conflict before making a
  risky change.
- Safety, security, data preservation and hardware-write protection MUST NOT be
  weakened merely to satisfy a test or simplify an implementation.

Agents MUST distinguish a requested production change, its required regression
tests, necessary documentation, and unrelated cleanup or refactoring. Unrelated
improvements belong in a separate task unless essential to correctness.

## 2. Project-wide Single Source of Truth

Every authoritative fact has exactly one owner. Other layers may read, project,
cache or orchestrate it, but MUST NOT create a second independent authority. A
cache, UI model, marker, preview, test fixture or derived state MUST be
rebuildable from its authoritative source or explicitly treated as
non-authoritative.

| Concern | Authoritative source | Non-authoritative projections |
|---|---|---|
| Static EMS configuration and device activation | `config/config.json`, validated by EMS/Core | Admin forms, browser draft, preview JSON |
| Mutable EMS runtime/operator state | `data/runtime-state.json` through EMS-owned validated writers | Dashboard/Admin display state |
| Config schema and semantics | EMS/Core config modules and generated template contracts | Admin serializer guesses |
| Running containers, image identities and health | Docker daemon/runtime inspection | Cached Admin release selections |
| Desired deployment layout | Standard `docker-compose.yml` plus canonical install paths | Temporary staging compose files |
| EMS control calculations and write eligibility | EMS/Core control and safety modules | Admin UI labels or browser decisions |
| Backup/restore semantics | EMS/Core / `emsctl` backup and restore implementation | Admin orchestration and progress UI |
| Guided workflow identity and lifecycle | Validated durable workflow/transition record owned by Admin | Browser state, pollers, URL, local storage |
| Workflow artifact cleanup-scope ownership | Validated durable artifact claim; exact owner/workflow identity embedded in the artifact or sidecar; or a canonical workflow-scoped path derived from the exact workflow ID | File existence, file name or known global location |
| Permission to delete an in-scope artifact | Exact ownership proof and canonical-path validation | Cleanup-scope membership alone |
| System Build identity | Validated paired Admin/EMS build metadata and digests | Selected tag text |
| Diagnostics contract | EMS diagnostics service and versioned schema | CLI or UI formatting |
| Authentication secret | Shared validated password/auth store | Session/UI state |
| Shared UI design tokens (colour, surface, shape) | One token contract that every surface reads | Per-surface `:root` copies in Admin, Dashboard or Appliance CSS |

### Device activation invariant

Device enabled/disabled state belongs to the logical device configuration, not
to its selected transport. A Maintenance transport switch API ↔ Local MQTT ↔
Zendure MQTT MUST preserve the device's current enabled state. A new device
added through Guided Setup MUST be enabled by default. A device becomes disabled
only through an explicit operator/config action, never as an accidental side
effect of changing transport.

Activation authority MUST NOT be duplicated in transport-specific objects.
Transport adapters describe connectivity and capabilities, not whether the
logical device is enabled.

### Shared design-token invariant

Admin, Dashboard and Appliance are separate deployables, but they render one
product and read one set of design tokens, `frontend/shared/styles/tokens.css`.
A colour, surface or shape value that more than one surface uses has exactly
one authoritative definition there; a per-surface `:root` block would be a copy,
and copies drift silently because a slightly different border alpha looks like
nobody's bug until a theme makes it three maintenance sites.

Adding a token to one surface that another surface already defines, or changing
a shared token in one surface only, is the prohibited pattern. Either extend the
shared contract, or give the new token a name that says it is surface-specific.
Where the deployment shape prevents a real import, a copy plus a contract test
comparing the blocks is the accepted substitute — the test is what makes it one
source rather than three.

How far a surface sits off the ground is one of those shared values, and there
are four of them: `--tone-well` is the page's own ground showing through
something cut into a surface, `--tone-card` is anything that sits on the page,
`--tone-inner` is anything that sits on one of those, and `--tone-hover` is
either of them under the pointer. A rule names one. Tinting one is how a surface
says something about itself — `color-mix(in srgb, var(--grid) 5%,
var(--tone-card))` is a card that is about the grid meter — but choosing the
level is not a rule's decision to make.

The prohibited pattern is a fill written into a rule: `color-mix(in srgb,
var(--veil) 3.5%, transparent)` and its forty relatives. Each is invisible on
its own and they are ruinous together — measured on the cockpit's Control view,
they turned twenty painted surfaces into thirteen tones two units apart, which
is a page with no levels at all and reads as a haze. A container that only holds
things — a rail, a tab bar, a wrapper — paints nothing and is separated by its
frame and its spacing; painting it is how a page grows a tone for something that
is not an object.

### Workflow ownership invariant

An artifact may enter a workflow cleanup scope only through one of these
authoritative ownership proofs:

- a durable artifact claim in the validated workflow record;
- exact owner and workflow identity embedded in the artifact or its sidecar;
- a canonical workflow-scoped path whose identity is derived from the exact
  workflow ID.

File existence, file name or a known global location are never ownership proof.
Browser state MUST NEVER authorize cleanup. Cleanup-scope membership does not
authorize deletion: deletion still requires exact ownership proof and
canonical-path validation.

### Paired-registry invariant

Where one authority cannot be derived from the other and the two must simply
agree — a declared config key and the object that must accept it, a write
allowlist and the routes that serve it, a series catalogue and the frontend that
requests it — the pairing itself MUST be tested by walking one side and
asserting the other honours every entry. Deriving is better where it is
possible; a pairing test is what makes two lists one source where it is not.

This is not a style preference. Six defects of exactly this shape shipped into
this repository and none of them failed anything:

- `devices[].ac_charge_enabled` and `devices[].max_charge_power_w` were
  documented, schema-validated and editable in Admin, and neither transport
  passed them to the device object. `resolve_max_charge_power_w`'s
  "an explicit setting always wins" was unreachable while its own docstring
  advertised it as the way to unblock an unidentified device.
- The runtime write allowlist carried an `ac_charge_control` section with no
  route behind it, so the feature could not be switched on from the dashboard.
- An analytics KPI integrated a series its tab never requested, and so did a
  second one that had been there since the tab was written.
- Two hardware models' product names matched no profile alias, so such a device
  resolves to unknown and stays telemetry-only for good.

Code review is the wrong net for these. A reviewer reads what is written, and
every one of these defects is something *missing*; what stood in the file looked
correct in isolation. An exception belongs in an explicit list with the reason it
is an exception — a name added there is a statement, not a way to silence a
failure.

## 3. Architecture boundaries

### EMS/Core

EMS/Core owns the control loop, target calculation, device-capability
interpretation, write gates, config schema and validation, runtime-state
semantics, diagnostics, backup/restore formats, and hardware-write execution.

### Admin Console

The Admin Console owns the authenticated UI, guided orchestration, workflow
presentation, preview and explicit confirmation, calls to EMS/Core tools,
Docker-operation coordination, and durable Admin workflow records.

Admin MUST NOT reimplement EMS control logic, invent a second config schema or
backup format, infer hardware-write authority from UI state, or treat browser
state as workflow truth.

### Docker/Bootstrap

Docker/Bootstrap owns the standard deployment shape, host-valid bind paths, and
container/compose lifecycle. Every installation path MUST converge on:

```text
config/config.json
data/
docker-compose.yml
```

### Frontend

Frontend state is presentation state only. It may render, collect input,
request previews, show progress and poll authoritative backend state. It MUST
NOT decide workflow ownership, transition authority, deletion permission,
write-gate permission, or whether an operation succeeded.

## 4. Safety and fail-closed behavior

This project controls real electrical hardware. Treat `outputLimit` writes,
`acMode`/`inputLimit` writes, SoC reconciliation, write-gate defaults, device
activation, transport selection, container replacement, config/compose writes,
backup/restore, workflow cleanup, authentication and CSRF as high risk.

When authority or safety cannot be proven, fail closed: do not mutate. Preserve
or return the established error or recovery state.

Agents MUST NOT make a test pass by loosening a write gate, defaulting an
unknown state to enabled, assuming reconnect means success, deleting an
unproven file, bypassing exact operation identity, forcing a frontend button
enabled, or silently accepting malformed state.

Simulation, replay and test configurations MUST remain hardware-safe. Normal
tests MUST NOT contact or control real LAN devices. Any hardware integration
test MUST be explicit, isolated and clearly marked.

## 5. One owner for each mutation path

Before adding a writer, launcher, reconciler or cleanup path, identify the
existing owner. Current examples include:

| Mutation | Owner |
|---|---|
| Runtime AC intent writes | Runtime intent reconciler |
| Admin replacement launch | One `SystemAlignmentService` gateway |
| Runtime-state edits | EMS-owned validated runtime writer |
| Config apply | Validated config/Core path |
| Workflow cleanup | One backend lifecycle/cleanup service |

A second direct mutation path MUST NOT be added for convenience. A new caller
MUST reuse the owner, extract a shared service, or route through the existing
gateway. Tests SHOULD assert important single-call-site or single-owner
invariants where practical.

## 6. Contract-first bug fixing and feature development

Safety-relevant work and bugs follow this contract-first sequence:

1. Reproduce the behavior with a failing test.
2. Prove that it fails for the reported reason.
3. Implement the smallest correct production change.
4. Keep the regression test.
5. Run focused and broader validation.

The pre-fix test MUST fail for the intended reason, not merely match a proposed
implementation. Prefer public or service-level behavior. Synthetic stores and
fakes are appropriate for precise concurrency interleavings, with route or
integration coverage when the real boundary matters.

Contract-first coverage is required for control math, write gates, device
activation, transport switching, workflow state, container dispatch, config
apply, backup/restore, auth/CSRF, cleanup ownership, and diagnostics schemas.

## 7. Concurrency and lifecycle rules

Concurrency regressions MUST use deterministic synchronization such as
`threading.Event`, `Barrier`, `Condition`, explicit fake launchers/stores, or
request/response coordination. Arbitrary sleeps MUST NOT create ordering. Every
concurrency test MUST state the protected interleaving.

For in-process coordination, durable state remains authoritative, coordinator
memory only serializes callers, and process-local claims are not durable truth.
Completed coordinator entries SHOULD be retired safely rather than retained
forever to mask a race.

Process-crash windows MUST be documented honestly. Exactly-once behavior MUST
NOT be claimed beyond what the implementation and tests prove.

## 8. Code design and scope discipline

Prefer small focused functions, clear names, immutable authority/identity value
objects, one responsibility per service, existing validators/helpers, and
explicit error contracts.

Avoid large nested condition trees, duplicated state machines or serializers,
path-existence heuristics, browser-authoritative logic, broad refactors inside
a bug fix, and copied test helpers.

Edit the smallest relevant module. Do not move focused logic into the large
entry script or `ems/controller.py` when a dedicated module owns it. Do not add
a one-use abstraction unless it clarifies an important authority boundary.

## 9. Code comments and docstrings

- Comments MUST explain why, not what.
- Keep inline comments minimal and prefer self-explaining code and focused
  helpers.
- Use comments for non-obvious safety or architecture decisions only.
- Keep docstrings short and factual.
- Put detailed behavior matrices in tests and technical documentation.

Do not add control-flow narration, comments that repeat code, implementation
essays inside functions, or comments on every new block. Correct or remove
misleading and obsolete nearby comments when touching their code.

## 10. Language and naming

Agent communication and final reports to the project owner MUST be in German.
Source code, identifiers, comments, docstrings, commit messages, and technical
API/error identifiers MUST be in English.

Public error codes MUST remain lowercase, underscore-separated and stable when
already contractual. Public JSON fields, CLI options, events and error codes
MUST NOT be renamed casually.

## 11. Frontend and UI rules

Use established Admin and Dashboard patterns, reuse existing tokens and
classes, and do not create a new visual system. The Modern dashboard
(`frontend/dashboard-modern/`, the dashboard's `/`), the Modern Admin console
(`frontend/admin-modern/`, the Admin server's `/`) and the Modern Appliance
Manager (`frontend/appliance-modern/`, the Manager's `/`) have one visual
system, built from the shared design system in `frontend/shared/`, and
[`dashboard-modern-style-guide.md`](dashboard-modern-style-guide.md) is its
rule set. Every rule there binds every app alike. Read that guide before UI
work. A part, helper, string or token more than one app can use lives once in
`frontend/shared/`, never copied into one app. The Classic front ends of the
dashboard, the Admin console and the Appliance Manager have been removed. A Modern source
change is committed together with its rebuilt output in
`dashboard/static/modern/`, `admin/static/modern/` or
`appliance/static/modern/` -- all three, when the change is in
`frontend/shared/`.

Keep semantic labels, inputs, selects and buttons, keyboard accessibility,
escaped dynamic text, and authentication/CSRF gates. Prefer `textContent` and
safe DOM APIs. Raw dynamic values MUST NOT be written to `innerHTML`.

Frontend controls reflect backend authority. Tests MUST NOT manually enable
disabled buttons, force-click past gates, or inject fake authoritative state
into the DOM.

Frontend extraction tests SHOULD use one shared helper-dependency registry, a
dependency-aware resolver, or public browser-level behavior rather than
per-test transitive `admin.js` dependency lists. Do not mix that refactor into
unrelated work; record it as technical debt when encountered.

## 12. Test isolation and resource discipline

Normal automated tests MUST be deterministic, isolated and independent of real
Zendure devices, LAN mDNS, unprovisioned MQTT brokers, developer config,
browser-session leftovers, test order, or prior test state. Setup/reset MUST
leave no cross-test state. Use exact bytes or hashes when preservation matters.

### Scratch space

A broad run writes tens of GB of temporary data, though a passing test gives
its directory back when it ends, so only a few hundred MB are held at once
unless many tests fail. A temporary filesystem that fills part-way through does
not produce a test failure: the run dies with an internal error and every later
command on the host fails for reasons unrelated to the code, which makes real
failures indistinguishable from environment noise.

Point `TMPDIR` at a filesystem with room before a broad run. `tests/conftest.py`
refuses one that cannot fit and names the fix; `EMS_ALLOW_SMALL_SCRATCH=1`
overrides it deliberately. Leftover `pytest-of-*` and appliance e2e directories
are disposable scratch.

Host-specific paths belong in the operator's own always-loaded configuration,
not here: this file has to stay true on a machine that is not the maintainer's.

### Playwright

- An end-to-end test of what a user does drives every step through the web
  page: no API request to take a step or to wait for one, no reload to make the
  page catch up, no shortcut the user does not have. Preparing the world before
  the journey and checking its effect afterwards (the config file, the EMS
  reading) are not steps. A test that sends a request no page would send, to
  prove the server refuses it, is an authority test, not a user journey. The
  mapping end-to-end run passed while a user could not finish it: it polled the
  API, registered a broker over it and reloaded the page, the three steps the
  page did not offer.
- Do not use arbitrary `waitForTimeout`; use response, event or locator
  authority.
- Hold previews and temporary resources in `try/finally`.
- Use `Promise.all` for an action plus its expected response where needed.
- Run stress cases sequentially and resource-consciously, using `--workers=1`
  when isolation is the purpose.
- Do not run multiple full browser and stress suites concurrently.
- Check available RAM, swap pressure, load and stray browser/test runners before
  or during long stress runs.

If exhaustion produces broad timeout or teardown failures, stop the invalid
run, report an environment/resource failure, free resources and repeat under
controlled conditions. Do not hide resource failures by globally increasing
timeouts without evidence. Remove generated reports, traces, screenshots and
videos before committing unless requested.

## 13. Tooling rules and fallbacks

When GitNexus is available and indexed, use impact analysis before editing
important symbols, query/context for unfamiliar flows, and `detect_changes`
before committing. Tool-managed GitNexus blocks MUST NOT be edited manually;
the one exception is the owner's cut of the block in `CLAUDE.md`, below.
Repository-local GitNexus CLI and MCP invocations MUST use
`scripts/gitnexus-project` so `.gitnexusrc` and the analyzer writer lock apply.
Repository-local analyze invocations MUST pass `--force` until the documented
GitNexus 1.6.9 incremental LadybugDB/FTS failure is resolved.

The GitNexus block in `AGENTS.md` and `CLAUDE.md` is **frozen on purpose**:
`scripts/gitnexus-project` passes `--skip-agents-md`, so the analyzer never
rewrites it. In `AGENTS.md` its symbol and relationship counts are stale by
design; nothing reads them, and a commit that refreshes them collides with
every other branch that did the same. In `CLAUDE.md`, which every session
loads, the block was cut by hand to the rules that bind every session (owner's
decision, 2026-11-23); the full reference is
[code-intelligence.md](code-intelligence.md). Refresh the index; do not commit
its counts, and do not run `analyze` outside the launcher.

A stale index is an agent's to fix, not to work around: re-running the analysis
through `scripts/gitnexus-project` is pre-authorized and needs no separate
instruction. Report that it was refreshed and against which revision. An agent
keeps the index current for the code it relies on before it uses `impact`,
`detect_changes` or `query`, and refreshes it unasked (owner, 2026-11-25). The
one limit is concurrency: two agents never refresh at the same time. An agent
normally works alone; when another agent instance works on the code in
parallel, the owner says so in the task, and the refresh is then left to the
agent the owner names, or else to the one that was there first.

If GitNexus is unavailable, stale or fails, do not pretend it was used. Perform
a manual blast-radius review with symbol/reference searches; inspect callers,
routes, tests and docs; report the limitation; and continue only when safe.

When Serena is available, use it for current symbol bodies, references, precise
edits and diagnostics. Otherwise use repository search, language tooling and
direct inspection. GitNexus and Serena complement one another; neither replaces
tests or architecture reasoning.

Agents MUST NEVER claim a tool, CI run, browser, hardware test or command
succeeded unless it actually completed.

## 14. Security and secrets

Never commit or expose passwords, API keys, MQTT credentials, private tokens,
unnecessary real serial numbers or private IPs, production configs, session
cookies, or backup passwords. Use anonymized fixtures.

Authentication, CSRF, path canonicalization, symlink/traversal protection,
strict tag/image validation and secret redaction MUST NOT be weakened. Validate
shell and Docker inputs and pass them without unsafe interpolation. The browser
MUST NOT provide arbitrary image references, compose paths or shell commands
when the server can derive them.

## 15. Filesystem and artifact ownership

Use canonical paths and validate their boundaries. Ownership MUST NOT be
inferred from location, file name, existence, mtime or a browser claim.

For workflow artifacts, use only the three authoritative cleanup-scope proofs
defined in the workflow ownership invariant above. Cleanup-scope inclusion is
not deletion authority. Deletion still requires exact ownership proof and
canonical-path validation.

Unproven files remain untouched and produce a recoverable/review state. Cleanup
MUST be idempotent. Every temporary artifact MUST have an owner and lifecycle.

## 16. Documentation and public contracts

Behavior changes MUST update their owning documentation. Do not duplicate the
same normative rule across documents; link to its canonical owner.

Contract changes require tests for relevant JSON schemas, diagnostics fields,
config-template generation, CLI behavior, HTTP responses, workflow stages,
error codes and documentation links. Incompatible changes MUST bump the
relevant schema/version and document migration or compatibility. Documentation
MUST NOT claim a stronger safety guarantee than the implementation proves.

## 17. Git discipline

At task start, record:

```bash
git branch --show-current
git rev-parse HEAD
git status --short
git stash list
```

Preserve unrelated work. Never use `git reset --hard`, `git clean -fd`, a force
checkout over user changes, unrelated stash mutation, history rewriting beyond
the folding below, or a push without explicit instruction.

Task work happens in a worktree of its own. The main checkout is what the code
tools read, so an agent working alone keeps it current (owner, 2026-11-25): it
may switch it to `main` and fast-forward it to `origin/main`, but only with a
clean `git status`, never over uncommitted work, never touching a stash, and
not while a process reads from it, such as a local Admin test server or a
browser suite serving its built assets.
When the owner announces a parallel agent, neither of them changes the main
checkout.

A file that is copied aside so it can be put back — a stylesheet perturbed to
prove a contract bites, a config swapped to measure a baseline — is copied to a
name of its own, and the restore is verified. `cp a/styles.css b/styles.css
backup/` writes both to `backup/styles.css`: the second copy is refused, the
first is silently the wrong file, and putting it back overwrites a file with its
neighbour. This has cost work here. Back up to `backup/dashboard.css` and
`backup/appliance.css`, and confirm the restore with `md5sum -c` rather than by
reading the command that was meant to do it.

Before commit, run `git diff --check`, `git status --short`, and
`git diff --stat`, then inspect every changed file. Commits MUST be small,
logical, in English, and have no Co-Author trailers. Use test-before-fix commits
when explicitly required.

Commits are folded by theme: one finished change per commit, with its tests and
documentation. A correction found in review, and any later fix that belongs to
an existing commit of the branch, is folded into the commit it corrects, never
stacked on top as a separate fix. Folding is allowed after a push as well: the
branch is then pushed with `git push --force-with-lease=<branch>:<old head>`,
never a bare `--force`, and never onto `main`. A pull request that conflicts
with `main` is brought up to date the same way, its commits put onto
`origin/main` in a worktree of their own, not `main` merged into it.

Branch names are `<type>/<topic>` with no date: `fix/appliance-package-index`,
not `fix/appliance-package-index-2026-11-02`. The commits already carry the
date. A pushed branch is renamed only while it has no pull request, because
deleting the old remote name closes one.

Do not commit generated reports, local state, traces, screenshots, temporary
archives, secrets or unintended scratch files. After commit, run
`git status --short` and `git log --oneline -5`. The tree SHOULD be clean unless
the task explicitly requires otherwise. There is no push without explicit
instruction.

Source and review archives MUST be produced with
`scripts/appliance-create-source-bundle.sh`. It archives the git object tree
rather than the working directory, so file modes and symlinks survive, and it
verifies the result against that tree before handing it over — an archive that
does not round-trip is deleted rather than delivered. Two previous review
archives arrived with the six `local-fs.target.wants` persistence symlinks
flattened into regular files, which produces a tree that still builds, generates
six mount units, activates none of them, and loses every write to the shared
paths at the next boot.

The bundle also carries the history under `.git`: a clean clone with every
tag, HEAD detached at the archived revision, and no remotes, branches, hooks,
reflogs or worktree links, so the extracted tree is a checkout whose
`git describe` and `git log` answer. The verification holds that clone to the
same standard as the tree — the bundled revision, the repository's tags,
complete objects, and nothing that would run code where it is extracted. A
shallow repository is refused rather than bundled, because its tags and history
are not all there to carry.

## 18. Validation and release claims

Validation MUST match the changed risk. Use the applicable baseline:

```bash
ruff check .
python -m compileall -q admin appliance ems dashboard mqtt_mapping scripts tests emsctl.py ems-solarflow-api-control.py
python tools/build_config_template.py --check
python tools/check_third_party_licenses.py
git diff --check
```

That list is the "Repo static checks" job, in the order it runs them, so a green
run here is the same evidence CI is about to produce. It used to leave out
`appliance` and the licence inventory, which made the local baseline weaker than
the gate it stands in for -- the failure mode being a push that looks validated
and comes back red on something that was never run.

CodeQL belongs to that baseline. GitHub's code scanning analyses a pull request
only once it is pushed, and an alert the change introduces turns its check
red, so a branch is scanned locally before it is pushed, for both languages
and with the same code-scanning suites. The database is built from a
directory, ignored files included, so scan a clean checkout of the branch (a
throwaway worktree), not a working tree with local research or agent copies:

```bash
codeql database create <db-python> --language=python --source-root=. --overwrite
codeql database analyze <db-python> --format=sarif-latest --output=python.sarif \
  codeql/python-queries:codeql-suites/python-code-scanning.qls
codeql database create <db-js> --language=javascript-typescript --source-root=. --overwrite
codeql database analyze <db-js> --format=sarif-latest --output=javascript.sarif \
  codeql/javascript-queries:codeql-suites/javascript-code-scanning.qls
```

A result the branch introduces -- one the default branch's scan does not have
-- is fixed before the push, never dismissed to get it through. Where a query
misreads the code, change the code so that it reads right; a sanitizer named
like a secret is the known case.

EMS/control changes additionally require focused tests, simulation and the
`power_control` gate, self-test, and the full non-Docker suite. Admin/frontend
changes require focused backend contracts, frontend extraction/contracts,
focused Chromium and Firefox, and full browser suites when release-relevant.
Docker changes require Docker-first tests where required env files exist.

Keep local and CI evidence separate. Report passed, failed, skipped,
deselected, timed out, not run and environment-blocked results accurately.
Never convert “in progress”, “likely green”, “passed previously” or “could not
run” into success. An RC or stable recommendation requires completed relevant
gates and no known blocker.

### Review until a round finds nothing

Every change is reviewed before it is pushed, and reviewed again after every
round that found something, until a round finds no defect (owner's decision,
2026-11-23). Two rounds that each found something are not a review that ended:
a pull request went out that way on 2026-11-23, and the review run after its
merge found a rollback that stopped surplus charging.

- A round is done by a reviewer that did not write the change, briefed with
  the code and its intent rather than the author's verdict, one at a time.
- Each defect it finds is fixed, with a test that fails without the fix where
  a test can show it (§6), and folded into the commit it corrects (§17); the
  folded state is the next round's subject. A question only the owner can
  decide is asked, and nothing is built on it until it is answered.
- A round is clean when it reports no defect, high, medium or low; nits are
  fixed or listed in the report. Content changed after the clean round needs
  another; a reworded commit message whose tree is unchanged needs only its new
  text checked, since a message makes claims too.
- The final report names the number of rounds, what each found, and that the
  last was clean (§19). "Reviewed" without that is not a claim to make.

## 19. Final-report requirements

Implementation reports MUST include, as relevant: starting and final branch and
HEAD; working-tree status; root cause; authority/source-of-truth decision;
production files changed; tests added; focused, full and browser results;
review rounds, what each found and whether the last was clean; CI status;
commits; push status; and remaining limitations. Disclose skipped tests,
environment failures, accepted limitations and untested hardware behavior.

## 20. Prohibited anti-patterns

- A second independent source of truth.
- A shared design token redefined per surface instead of once.
- A duplicate writer, launcher or reconciler.
- Browser state treated as backend authority.
- File existence treated as ownership.
- A transport switch accidentally changing enabled state.
- Deleting unproven files.
- Weakening safety gates to satisfy tests.
- Sleeps for deterministic concurrency.
- Force-clicking disabled UI controls.
- Raw dynamic `innerHTML`.
- A broad unrelated refactor in a bug fix.
- Long narrative code comments.
- Fabricated tool or test results.
- Commit or push outside the requested scope; no push without explicit
  instruction.
