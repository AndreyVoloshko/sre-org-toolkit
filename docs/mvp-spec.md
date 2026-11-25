# SRE AI Toolkit — MVP Specification

Nov 24, 2026 · @Andrii

## Summary

The MVP is four skills plus a local Python script, `sre`, in one git repository. An engineer asks Copilot or Claude Code to create, update, or find work in Rally, and the script does it through WSAPI with that engineer's personal key. No MCP servers, no hosting, no package installs.

- **Why this shape.** Rally MCP is disabled, a custom MCP server is unlikely to get onto the Copilot allowlist, and scripts must live in the repository. This is option E from the [architecture document](https://claude.ai/artifact/V741wsKfGSSsj6cefmBXwz).
- **What it does.** Creates work items from a Teams thread, an email, or an incident; updates status, sets blockers, links PRs; shows “my work” and a standup; sweeps up untracked work at the end of the day.
- **How writes are protected.** Only plan → preview → approval in the client → `apply`. PNR redaction and the absence of any delete path are enforced in code.
- **Timeline.** About 2 weeks to build and verify against your Rally once the preconditions are met. Then 3–4 days for documentation and setup, then rollout to the team.
- **Main constraints.** Teams and Outlook only via pasted text: Work IQ will not work without admin consent. ServiceNow only if your account can reach the Table API; otherwise, pasted text as well.

## Goals, scope, and success criteria

The MVP solves one problem: tracking work takes seconds, not minutes, and nothing from chats, emails, or incidents gets lost.

**Goals**

- **G1.** Create 1–10 Rally work items from pasted text with one sentence and one confirmation.
- **G2.** Update one of my items with one sentence: status, blocker, comment, PR.
- **G3.** A standup from Rally and GitHub with no manual collection.
- **G4.** An end-of-day sweep: untracked work from the day → new items and updates with one confirmation.
- **G5.** The same skills work in Copilot (VS Code agent mode, Copilot CLI) and Claude Code.

**Out of scope for the MVP**

- MCP servers, Copilot and Claude plugins, marketplaces.
- Jira: the adapter comes after the MVP; the interface is designed for it now.
- Work IQ, Splunk, automatic reading of Teams and Outlook.
- claude.ai: it has no local terminal.
- Deletion, bulk edits of other people’s items, changes to iterations and releases.
- Reports for the EM (toil share, iteration hygiene) — phase 2.

**Pilot success criteria** (2 champions, 2 weeks):

| Metric | Target |
| --- | --- |
| Drafts accepted with no edits or only minor edits | ≥ 70% |
| Writes to Rally without approval | 0 |
| PNR data reaching Rally on the test corpus | 0 |
| From pasting a thread to a work item ID | ≤ 1 minute |
| Champions use it without reminders | 5 working days in a row |

## Decisions

Ten decisions shape the MVP. Any of them changes only by editing this table.

| # | Decision | Why | Cost |
| --- | --- | --- | --- |
| D1 | Local CLI in the repository instead of MCP | Rally MCP is disabled; a custom MCP is unlikely to be allowlisted; scripts must live in the repository | No claude.ai; the agent needs a terminal |
| D2 | Python 3.11+, standard library only | Nothing to install; `urllib`, `json`, `tomllib` cover everything | A small home-grown HTTP client; no OS keychain access |
| D3 | Each engineer’s personal keys, in a file outside the repository | Permissions and authorship match the key owner; no shared service account | Keys sit on disk; rotation is needed |
| D4 | Two-step writes: `plan` → `apply`; `apply` always waits for approval in the client | The person sees exactly what will reach Rally; the agent cannot skip the step | One click per write |
| D5 | PNR and PII redaction in code on every text field | A model can make mistakes; code is predictable | False positives; patterns to agree with security |
| D6 | Tracker-neutral interface; the MVP ships a Rally adapter | Moving to Jira Cloud without rewriting skills | A thin abstraction layer |
| D7 | Teams and Outlook via pasted text and a handoff prompt for M365 Copilot | Work IQ does not work without admin consent; everyone has M365 Copilot | A manual copy step |
| D8 | ServiceNow as an optional, read-only adapter | API access is not guaranteed | Without access, incidents are pasted too |
| D9 | GitHub via the `gh` CLI and local `git` | Engineers are already signed in; no extra token | `gh` must be installed |
| D10 | `install.py` copies skills, the agent, and the hook into personal Copilot and Claude folders | Skills are available in any repository the engineer works in | Rerun install after `git pull` |

## Preconditions

Do not start the build without P1 and P2; the rest can be closed in parallel.

- [ ] **P1. Security sign-off on the data flow.** Text from Rally items, threads, and incidents goes to the Copilot or Claude model. AI is disabled in Rally at the subscription level, so an explicit answer is needed: may we work this way with a personal API key?
- [ ] **P2. A test project in Rally.** API keys [do not work](https://knowledge.broadcom.com/external/article/57523/how-to-authenticate-and-get-rally-data-u.html) in the Rally Sandbox, so we test in production, in a separate project where creating items bothers no one.
- [ ] **P3. Two Rally keys for the pilot engineers:** read-only and full-access. A subscription admin [can disable](https://knowledge.broadcom.com/external/article?articleId=10814) key creation — check this first.
- [ ] **P4. Policy allows the agent to use a terminal:** agent mode in VS Code, Copilot CLI, skills enabled.
- [ ] **P5. Python 3.11+ and `gh` on team machines,** with `gh` signed in to Sabre’s GitHub.
- [ ] **P6. ServiceNow:** check whether your account can reach the Table API. ServiceNow API keys [are issued by an instance administrator](https://www.servicenow.com/docs/r/oL66E_cwDD_tnWQYzYPRdA/hYKmVuHtnNXBo0xe8AlP5Q). Does not block the MVP.
- [ ] **P7. A local folder for the repository** connected to the Claude app — for the build.

## Scenarios and acceptance criteria

These five scenarios are the MVP acceptance test. Each one passes in VS Code agent mode, Copilot CLI, and Claude Code.

### S1. Work items from a thread or an email

Example: “Create work items from this thread” + pasted text, or an `sre-items` block from M365 Copilot.

- The agent shows 1–10 drafts in one table: type, title, service, owner, iteration, tags, source.
- Each draft is checked for duplicates; a likely duplicate is offered as an update instead.
- The preview shows redaction counts by type; PNR locators, passenger names, emails, and phone numbers are replaced.
- Nothing appears in Rally without approval of `apply`.
- After `apply`: IDs and links, plus a suggested branch name `US1234-<slug>`.

### S2. Follow-up for a ServiceNow incident

Example: “Create a follow-up for INC0123456”.

- With API access, `sre snow get` pulls the incident; without it, the agent asks for the text.
- The item gets the `incident-followup` tag and the incident number in its description.
- If an item for this incident already exists, an update is proposed instead.

### S3. Updating my item

Examples: “US1234 done, PR #87”, “DE456 blocked — waiting on networking”.

- Status changes only to a value from the profile list; otherwise a clear error, not a write.
- A blocker is never set without a reason.
- The PR is linked to the item; the comment goes to Discussion.
- Other people’s items change only when their ID is named explicitly.

### S4. My work and standup

Example: “what am I working on”, “standup”.

- Read-only, no approvals.
- Format: yesterday / today / blockers. Sources: my items and the iteration in Rally, my PRs and commits from the previous working day.
- Every line carries an ID or a link.

### S5. End-of-day sweep

Example: “/eod” at the end of the day.

- Collects the day’s commits and PRs, the agent session log, the group’s incidents (if access exists), and pasted notes.
- Matches them against open items and proposes for each: update, create, or skip.
- One confirmation for the whole list; items can be struck out before `apply`.
- Skipped items stay in the log until the next sweep and are not lost.

## Architecture and write flow

Three layers: skills decide what to do; the `sre` CLI checks and executes; adapters talk to Rally, ServiceNow, and GitHub. Reads go straight through; writes only via a plan.

&#91;embedded content: write flow · 7 steps, 2 human decisions\]

The two confirmations do not duplicate each other: “yes” in the chat is a decision about content; the client’s permission prompt is a technical guarantee that the agent cannot run `apply` on its own. On disk, the layers look like this:

```mermaid
flowchart TD
    client["Copilot / Claude Code"] --> skill["skill (SKILL.md)"]
    skill -->|calls| cli["python3 tools/sre.py ‹command›"]
    cli --> local[("plans + redact + audit<br/>~/.sre-toolkit")]
    cli --> adapters["adapters"]
    adapters --> rally["rally.py"] --> wsapi[("Rally WSAPI<br/>RO / RW key")]
    adapters --> snow["servicenow.py"] --> table[("Table API<br/>read-only")]
    adapters --> gh["gh / git"] --> github[("PRs, commits,<br/>documentation")]
```

## The `sre` CLI

One script, `tools/sre.py`; every command is a subcommand. Reads return JSON for the agent (`--json`) or a table for people. Only `apply` writes.

| Command | What it does | Key | Priority |
| --- | --- | --- | --- |
| `sre doctor` | Checks Python, keys, Rally access, workspace, project, tags and states from the profile, `gh`, ServiceNow | Rally RO | Must |
| `sre whoami` | User, workspace, project | Rally RO | Must |
| `sre search --text --service --state --type --limit` | Finds open items, including for duplicate checks | Rally RO | Must |
| `sre get <ID>` | Item by FormattedID: fields, children, latest comments | Rally RO | Must |
| `sre mine [--state] [--iteration current]` | My items | Rally RO | Must |
| `sre iteration [--current]` | The project’s current iteration: items and blockers | Rally RO | Should |
| `sre plan create --file items.json` | Validation, redaction, duplicate check → plan and preview | Rally RO | Must |
| `sre plan update <ID> [--state] [--block "reason"] [--unblock] [--comment] [--link-pr URL]` | Plan a change to one item | Rally RO | Must |
| `sre plan show <plan-id>` | Show a plan’s preview again | — | Must |
| `sre apply <plan-id>` | Execute a plan. The only command that writes | Rally RW | Must |
| `sre activity --since <date>` | My commits in repositories from the profile, PRs via `gh`, the session log | — | Should |
| `sre worklog add` | Hook entry into the session log (JSON on stdin) | — | Should |
| `sre snow mine --since 1d`, `sre snow get <INC>` | The group’s incidents; an incident by number | ServiceNow | Could |
| `sre redact` | Run text from stdin through redaction | — | Must |

Conventions:

- **Exit codes:** 0 — success, 2 — validation error, 3 — authentication, 4 — API error, 5 — plan expired or changed.
- **Stable JSON output:** errors are JSON too, with a code and a readable message.
- **Keys are never passed as arguments** and never printed; otherwise they would land in shell history and in the agent’s context.
- **Gentle on Rally:** pagination and `fetch` of only the fields needed.

## Adapters

Every tracker adapter implements one interface: skills and the CLI do not know which tracker they talk to.

```python
class Tracker(Protocol):
    def whoami(self) -> User: ...
    def search(self, q: SearchQuery) -> list[WorkItem]: ...
    def get(self, item_id: str) -> WorkItem: ...
    def my_items(self, state: str | None, iteration: str | None) -> list[WorkItem]: ...
    def iteration(self, which: str = "current") -> Iteration: ...
    def create(self, item: WorkItem) -> Ref: ...
    def update(self, item_id: str, change: Change) -> Ref: ...
    def comment(self, item_id: str, text: str) -> Ref: ...
    def link_pr(self, item_id: str, url: str, title: str) -> Ref: ...
    # no delete, now or later
```

### Rally WSAPI — Must

- **Endpoint and auth:** `https://rally1.rallydev.com/slm/webservice/v2.0`, header [`zsessionid`](https://knowledge.broadcom.com/external/article/57596) with the API key. The read-only key for reads, the full-access key for `apply`.
- **Objects:** HierarchicalRequirement (story), Defect, Task, ConversationPost (Discussion), PullRequest (Connection), Iteration, Project, Tag, User.
- **Reads:** queries scoped to the profile’s project, `fetch` with an explicit field list, pagination via `start` and `pagesize`. FormattedID → ObjectID via the query `(FormattedID = US1234)`.
- **Create:** POST `/<type>/create`; reference fields are objects with [`_ref`](https://knowledge.broadcom.com/external/article/443347/error-creating-artifacts-via-wsapi-due-t.html); tags [must already exist](https://knowledge.broadcom.com/external/article/92716/wsapi-create-an-artifact-with-a-tag-usin.html) — the script never creates them, `doctor` checks them.
- **Update:** POST to the object URL `/<type>/<oid>`. Stories use ScheduleState, tasks use State, defects have both; the mapping lives in the profile. A blocker is Blocked + BlockedReason.
- **Errors:** `OperationResult.Errors` → exit code 4 with Rally’s message. Exact field names for PullRequest and ConversationPost are checked against your subscription’s WSAPI Documentation in week one.

### ServiceNow Table API — Could

- GET only, on `/api/now/table/incident`: `sysparm_query` filtered by group and date, `sysparm_fields` — number, short description, priority, state, CI, dates.
- Auth: your personal account (basic) or an API key if an administrator issues one. If sign-in is SSO-only, the API is out of reach and we paste instead.
- Switched on by a profile flag; incident data goes through the same redaction.

### GitHub — Should

- PRs via `gh search prs --author @me --updated ">=<date>"`; commits via `git log --author --since` across the profile’s repositories.
- Documentation (markdown in repositories) is read by the agent directly from clones or via `gh` — no separate adapter. Skills can put a runbook link in an item’s description.

### Jira Cloud — after the MVP

The same interface over the REST API; `state` becomes a transition, and required fields come from the project scheme.

## Work item model and plan format

The agent writes drafts as JSON against one schema. The CLI turns them into a plan, and only a plan can reach Rally.

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `type` | story / defect / task | Yes | A task needs a `parent` |
| `title` | string, ≤ 120 chars | Yes | An outcome, not an activity |
| `context` | markdown | Yes | Why the item exists; goes through redaction |
| `done_criteria` | list of strings | Yes for story and defect | Checkable conditions |
| `service` | string | Yes | Only from the profile’s `services` |
| `owner` | string | No | Defaults to the key owner |
| `parent` | FormattedID | For tasks | An existing story or defect |
| `iteration` | current / next / none | No | Defaults to current |
| `estimate` | number | No | — |
| `tags` | list | No | Only from the profile’s `tags` |
| `source` | kind + ref + note | Yes | kind: thread, email, incident, session, pr |

Example input for `sre plan create`:

```json
{
  "items": [
    {
      "type": "story",
      "title": "Alert on PNR sync queue lag above 5 min",
      "context": "Lag spikes went unnoticed during the last incident.",
      "done_criteria": ["Alert with runbook link", "Verified in staging"],
      "service": "<service>",
      "tags": ["incident-followup", "reliability"],
      "source": {"kind": "incident", "ref": "INC0123456"}
    }
  ]
}
```

A plan is stored in `~/.sre-toolkit/plans/<plan-id>.json` and holds: the author, creation and expiry times (15 minutes), the operations after redaction, duplicate candidates, a redaction summary, and a SHA-256 of the operations. The preview looks like this:

```text
Plan p-7f3a · 2 operations · expires in 15 min · redactions: PNR×2, email×1
#  OP      TARGET  TITLE / CHANGE                           SERVICE  TAGS
1  create  story   Alert on PNR sync queue lag above 5 min  <svc>    incident-followup
2  update  US1234  state: In-Progress → Completed; PR #87
Duplicates: #1 looks like US1190 — check before apply
```

`apply` checks that the plan has not expired, the hash matches, the user is the same, the operation count is within the limit, and a second redaction pass finds nothing. Once executed, the plan is marked applied, and a second `apply` is impossible.

## Security, secrets, and data

Security rests on code and client settings, not only on instructions in a prompt.

### Secrets

- Keys live in `~/.sre-toolkit/credentials.toml` with mode 600 (on Windows, readable only by the profile owner). The `SRE_RALLY_KEY_RO` and `SRE_RALLY_KEY_RW` environment variables take precedence. `doctor` checks the file permissions.
- A key is never printed and never appears in arguments, logs, plans, or the audit trail.
- The agent must not read the key file: a rule in `AGENTS.md` and a deny rule in Claude Code. Copilot has no technical read block — the rule and the file’s location outside the workspace protect it.

### Write approval

`install.py` configures the clients so that `sre.py apply` always waits for a person to confirm:

- **VS Code:** a `false` rule for `sre.py apply` in [`chat.tools.terminal.autoApprove`](https://code.visualstudio.com/docs/agents/run/approvals).
- **Claude Code:** an ask rule for `sre.py apply` in `permissions`.
- **Copilot CLI:** shell commands require confirmation by default; the documentation says never to run it with all tools allowed.

Reads (`search`, `get`, `mine`, `doctor`) can run without confirmation: that is safe and saves clicks.

### Redaction

| Type | Example | How it is caught |
| --- | --- | --- |
| Email | name@domain.com | Regex |
| Phone number | +48 600 000 000 | Regex with a minimum length |
| Passenger name in GDS format | SMITH/JOHN MR | SURNAME/GIVENNAME + title |
| PNR locator | ABC12D | 6 chars A–Z0–9 next to the words PNR, locator, record, RLOC |
| Ticket number | 13 digits | Regex |
| Card number | 16 digits | Regex + Luhn check |
| Tokens and keys | Bearer …, JWT, Rally key | Regex + high entropy |

Matches are replaced with a label such as `[REDACTED:pnr]`. Rally FormattedIDs and incident numbers (US…, DE…, TA…, INC…) are allowlisted so they are not caught as locators. Patterns are agreed with security; the test corpus lives in `tests/`.

### Boundaries

- **Network:** only hosts from the profile — Rally, ServiceNow, and GitHub via `gh`.
- **No delete** in any adapter; a test checks that the code contains no DELETE requests.
- **Audit:** `~/.sre-toolkit/audit.jsonl` — time, user, operation, ID, names of changed fields, plan hash. No field text.
- **Local data** (plans, session log) is kept for 14 days and cleaned up automatically.

## Skills, agent, hook, and handoff prompt

Skills are thin instructions on top of the CLI: they tell the agent which commands to call and in what order. Everything that needs checking is done by the CLI.

| Skill | Triggers on | Steps | Priority |
| --- | --- | --- | --- |
| `sre-capture-work` | “create a ticket”, a pasted thread or email, an `sre-items` block, an INC number | Extract → `sre search` for duplicates → items.json → `sre plan create` → show the preview as is → `sre apply` after “yes” | Must |
| `sre-log-progress` | “US1234 done”, “blocked”, “link the PR” | `sre get` → `sre plan update` → preview → `sre apply` | Must |
| `sre-my-work` | “what am I working on”, “standup” | `sre mine`, `sre iteration`, `sre activity --since yesterday` → yesterday / today / blockers | Must |
| `sre-daily-sweep` | “/eod”, “what did I not track today” | `sre activity` + `sre snow mine` + notes → match against `sre mine` → one plan → `sre apply` | Should |

Shared rules in every skill: never paraphrase the preview; never call `apply` without an explicit “yes”; on errors, show the CLI’s message; write items in the profile’s language and reply in the user’s language.

**Agent `work-tracker` — Should.** A single entry point for work tracking. Copilot: `~/.copilot/agents/work-tracker.agent.md`; Claude Code: `~/.claude/agents/work-tracker.md`. Tools: terminal and file reads; file edits are not allowed. Persona: short answers, preview first, question second.

**Hook `session-end` — Should.** Copilot CLI: `~/.copilot/hooks/sre-worklog.json` on the `sessionEnd` event; Claude Code: `SessionEnd` in `~/.claude/settings.json`. It calls `sre worklog add` and records locally the time, folder, branch, and `git diff --stat`. Nothing goes over the network. VS Code hooks are in preview — not touched in the MVP.

**Handoff prompt for M365 Copilot — Should.** The file `handoff/m365-copilot.md` holds a ready prompt the engineer pastes into M365 Copilot directly in Teams or Outlook. M365 Copilot sees the thread and returns actions in a format that `sre-capture-work` accepts as is. This replaces Work IQ without admin consent.

```yaml
sre-items:
  - title: "Alert on PNR sync queue lag above 5 min"
    type: story
    service: "<service>"
    context: "What was discussed and why"
    done: ["Alert with a runbook link"]
    owner: "Name from the thread"
    source: "teams: <thread title>"
```

Redaction applies to this block too: M365 Copilot can carry personal data over from the thread.

## Repository layout and installation

One repository, no dependencies. Each engineer’s personal data lives outside the repository.

```text
sre-ai-toolkit/
├── README.md                 # short; full documentation is stage 2
├── AGENTS.md                 # rules for agents working on the toolkit itself
├── CLAUDE.md                 # @AGENTS.md
├── install.py                # installs skills, the agent, the hook, and approval rules
├── uninstall.py
├── profiles/
│   └── pnr-sre.toml          # project, services, tags, states, item language, repositories
├── tools/
│   ├── sre.py                # CLI entry point
│   └── sre_work/
│       ├── cli.py, config.py, model.py, plans.py, redact.py, audit.py
│       ├── activity.py, worklog.py, http.py
│       └── adapters/{base.py, rally.py, servicenow.py}
├── skills/
│   ├── sre-capture-work/     # SKILL.md + references/work-item.md, examples.md
│   ├── sre-log-progress/
│   ├── sre-my-work/
│   └── sre-daily-sweep/
├── agents/work-tracker.md    # source; install generates Copilot and Claude versions
├── hooks/                    # templates for Copilot CLI and Claude Code
├── handoff/m365-copilot.md
├── tests/                    # unittest: redaction, plans, Rally on recorded responses
└── evals/capture/            # 20 anonymized threads → expected drafts

~/.sre-toolkit/               # outside the repository, one per engineer
├── credentials.toml          # keys, mode 600
├── plans/                    # plans, 14 days
├── worklog/                  # session log, 14 days
└── audit.jsonl
```

`python3 install.py` does six things:

1. Checks Python and `gh`, creates `~/.sre-toolkit/`.
2. Copies skills into `~/.copilot/skills/` and `~/.claude/skills/`, filling in the absolute path to `tools/sre.py`.
3. Installs the `work-tracker` agent for Copilot and Claude Code.
4. Installs the `session-end` hook for Copilot CLI and Claude Code.
5. Adds approval rules: `apply` always asks for confirmation.
6. Runs `sre doctor` and prints what is missing.

Existing client settings are never overwritten: install adds its own keys and makes a backup first. To update, `git pull` and rerun `install.py`; to remove, `uninstall.py`.

## Testing and acceptance

Three levels of checks: automated tests with no network, evals of extraction quality, and manual acceptance on the Rally test project.

| Level | What we check | How | Bar |
| --- | --- | --- | --- |
| Unit tests | Redaction, validation, plans (expiry, hash, repeated apply), no DELETE anywhere | `python3 -m unittest`, no network | All green |
| Rally contract tests | Parsing WSAPI responses and errors | Recorded, anonymized responses | S1–S5 covered |
| Redaction corpus | 50+ lines with PNRs, names, phones, keys, and false-positive traps | Automated test + security review | 0 misses |
| Extraction evals | 20 anonymized threads → expected drafts | Run the skill in Copilot and Claude, compare field by field | ≥ 15 of 20 |
| Manual acceptance | S1–S5 in VS Code, Copilot CLI, and Claude Code | Checklist on the Rally test project | Every item |
| Pilot | 2 champions, 2 weeks | Metrics from “Goals” | Targets met |

Evals are built from the team’s real threads after manual anonymization: without them there is no way to measure extraction quality.

## Stages

Three stages before the team gets it: build the MVP, document and set up, roll out. Each ends with a checkable exit criterion.

| Stage | What I do | What you do | Exit criterion |
| --- | --- | --- | --- |
| 1. Build the MVP, ≈ 2 weeks | The repository in your folder: CLI with the Rally adapter, redaction, plans, 4 skills, the agent, the hook, install, tests | P1–P3; keys on your side; `doctor` and S1–S5 on the test project; 20 anonymized threads for evals | S1–S5 pass in all three clients; evals ≥ 15 of 20 |
| 2. Documentation and setup, 3–4 days | README; “Start in 15 minutes”: Rally keys, where to store them, where to download, install, doctor; scenarios with example phrases; troubleshooting; security FAQ; a handoff-prompt cheat sheet | Walk the guide on a clean machine of one engineer | An engineer installs the toolkit alone and creates a first item in 15 minutes |
| 3. Rollout, 2–3 weeks | Fixes from feedback and rejected drafts | A pilot with 2 champions, then a 30-minute team onboarding | Pilot metrics met |

My work environment cannot reach Rally: checks against live Rally run on your machine. You set up the keys yourself — I never see or enter them. After rollout, the next steps are the Jira Cloud adapter ahead of the migration and phase 2 from the architecture document.

## Open questions

The first four are needed before the build starts; the rest by the end of week one.

- [ ] Which operating systems does the team use: Windows, macOS, Linux, WSL? Paths, key-file permissions, and hook templates depend on it.
- [ ] Does everyone have Python 3.11+? If not, we target 3.9 and keep the profile in JSON.
- [ ] How is the business service marked in Rally: a tag, a custom field, or a project? Which fields are required, and which ScheduleState and State values are in use?
- [ ] Which Rally project do we use for testing?
- [ ] Which language are Rally items written in — English?
- [ ] `sre activity`: a fixed list of repositories in the profile, or a search for my PRs across the whole organization?
- [ ] `gh`: is it installed across the team, and which GitHub host — github.com or GitHub Enterprise Server?
- [ ] ServiceNow: SSO-only sign-in, or is there a password usable for the API? What is the team’s assignment group called?
- [ ] Who in security signs off the redaction patterns and the PNR locator format?

## Sources

- [Architecture document: SRE AI Toolkit, Rally → Jira](https://claude.ai/artifact/V741wsKfGSSsj6cefmBXwz)
- [Rally: API key in the zsessionid header, request examples](https://knowledge.broadcom.com/external/article/57596)
- [Rally: creating an API key and disabling keys for a subscription](https://knowledge.broadcom.com/external/article?articleId=10814)
- [Rally: why use a read-only key](https://knowledge.broadcom.com/external/article/98242/wsapi-why-should-we-generate-a-read-onl.html)
- [Rally: API keys do not work in Sandbox](https://knowledge.broadcom.com/external/article/57523/how-to-authenticate-and-get-rally-data-u.html)
- [Rally: reference fields with \_ref on create](https://knowledge.broadcom.com/external/article/443347/error-creating-artifacts-via-wsapi-due-t.html)
- [Rally: creating an artifact with a tag](https://knowledge.broadcom.com/external/article/92716/wsapi-create-an-artifact-with-a-tag-usin.html)
- [Rally: enabling AI features for a subscription](https://knowledge.broadcom.com/external/article/400044/rally-how-to-enable-ai-functionality-in.html)
- [pyral: PullRequest support as a Connection](https://pypi.python.org/pypi/pyral)
- [ServiceNow: configuring an API key for inbound REST](https://www.servicenow.com/docs/r/oL66E_cwDD_tnWQYzYPRdA/hYKmVuHtnNXBo0xe8AlP5Q)
- [VS Code: managing approvals and terminal auto-approval](https://code.visualstudio.com/docs/agents/run/approvals)
- [GitHub Copilot: adding agent skills](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/add-skills)
- [GitHub Copilot: hooks](https://docs.github.com/en/copilot/concepts/customizations/hooks)
- [Copilot custom agents in \~/.copilot/agents](https://aalmada.github.io/posts/Copilot-Custom-Agents/)
