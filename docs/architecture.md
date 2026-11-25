# SRE AI Toolkit: Rally → Jira work tracking with Copilot and Claude

Nov 24, 2026 · @Andrii

## Summary

**Decision of 24 November:** a custom MCP server is unlikely to get onto the Copilot allowlist, Work IQ has no admin consent, and scripts must live in the repository. So the MVP follows option E: skills plus a local CLI. Details are in the [MVP specification](https://claude.ai/artifact/V5mAwqUpu1PkxVSxKVBiHD); below are the research and the longer-term architecture.

Updated after the team’s answers. Recommendation: a thin custom MCP facade, `sre-work`, over Rally WSAPI (later over Jira Cloud), with a skills layer on top. Everything in one repository with two builds: a Copilot plugin and a Claude Code plugin.

- **The official Rally MCP is disabled for you.** A subscription admin turns Rally’s AI features on or off for the whole subscription. We work through WSAPI with a personal API key: permissions and authorship are the key owner’s.
- **Approval first, code second.** If AI in Rally was disabled on purpose, a custom facade with an API key works around that decision. Get an explicit yes from the Rally owner and security before the first line of code.
- **The facade pays off twice.** One set of `tracker_*` tools for Rally and Jira Cloud: the migration swaps an adapter, and skills stay unchanged. Write confirmation and PNR redaction live in the server code, not only in the prompt.
- **Context sources:** Teams and Outlook via Work IQ, ServiceNow incidents, GitHub, and documentation in GitHub. Splunk is phase 2.
- **Portability is unchanged:** Agent Skills (SKILL.md) + MCP; a build script generates agents, hooks, and commands.
- **MVP ≈ 4 weeks instead of three:** one week goes to the facade. The critical path is approvals: Rally, the Copilot MCP allowlist, admin consent for Work IQ, ServiceNow API access.
- **The main data risk is unchanged:** PNR and passenger personal data. Redaction happens in the server, before any write.

## The team’s answers and what they change

The disabled Rally MCP changes the tracker access layer; the other answers refine the context sources.

| Question | Answer | What changes |
| --- | --- | --- |
| Rally | SaaS; MCP disabled; an API key for read and write is available | A custom MCP facade `sre-work` instead of the official one; approval from the Rally owner comes first |
| Chat and email | Teams, Outlook | Work IQ is the main source for conversations |
| M365 Copilot | Probably yes | Check the license for every engineer and admin consent in Entra |
| Jira | Cloud | A Jira Cloud adapter in the same facade; Rovo MCP optional, for Confluence search |
| Incidents | ServiceNow, alerts from Splunk | ServiceNow read-only in the MVP; Splunk MCP in phase 2 |
| Documentation | GitHub, GitHub docs | GitHub MCP: files and repository search |

## Task 1. What already exists

Vendors have covered the tracker access layer. Nobody has covered the SRE process layer — what to track, from which sources, with which fields. Below, by layer, best first.

### Layer A. Tracker access (MCP)

| # | Solution | What it gives | Limits | Verdict |
| --- | --- | --- | --- | --- |
| 1 | [Rally MCP Server](https://techdocs.broadcom.com/us/en/ca-enterprise-software/valueops/rally/rally-help/rally/content-reference-mcp-tools.html) (Broadcom) | Endpoint `https://mcp.rallydev.com/mcp`; API key or OAuth; same permissions as the Rally UI; no delete by design; curated workflows + access to all of WSAPI | Since 2 October 2026 the default serves only 4 generic tools; the 26 legacy ones are at `/mcp/v1` | Disabled for you; revisit if it is turned on |
| 2 | [Atlassian Rovo MCP Server](https://github.com/atlassian/atlassian-mcp-server) | Jira, Confluence, JSM, Bitbucket, Compass; OAuth 2.1 or API token; one-click install for VS Code/Copilot and Claude | Atlassian Cloud only; [limits](https://www.atlassian.com/platform/rovo-mcp) of 1,000 calls/hour per site (Standard) | Use for Jira Cloud |
| 3 | [sooperset/mcp-atlassian](https://github.com/sooperset/mcp-atlassian) (OSS) | Jira Cloud and Server/Data Center 8.14+, PAT auth | Self-hosted, community support; Atlassian has no official DC MCP ([JRASERVER-78874](https://jira.atlassian.com/browse/JRASERVER-78874)) | Use if Jira ends up on Data Center |
| 4 | Aggregators: [StackOne](https://www.stackone.com/connectors/rally/mcp/) (68 Rally tools), Zapier, Composio | One API for Rally and Jira out of the box | Data passes through a third party — a separate vendor and security review | Only if the official MCP is prohibited |
| 5 | Community Rally MCP ([rally-mcp](https://www.pkgstats.com/pkg:rally-mcp) and small Python servers) | Read stories/defects, add tasks | Narrow scope, username/password, no support | Do not use |

What to know about Rally MCP. Current tools: `rally_search_workflows` and `rally_get_workflow` (Broadcom’s tested scenarios), `rally_openapi_search_tools` and `rally_openapi_invoke_tool` (any WSAPI operation except DELETE, with a `dryRun` parameter). The client tries a workflow first and falls back to searching for an API operation. The old named tools (`createRallyArtifacts`, `moveRallyArtifact`, `postRallyDiscussion`, `getMyRallyArtifacts`, and others) remain at `/mcp/v1` for compatibility — do not rely on them long term.

### Layer B. Context sources — where work comes from

| Source | Solution | Status and conditions |
| --- | --- | --- |
| Teams, Outlook, meetings | [Microsoft Work IQ MCP](https://learn.microsoft.com/microsoft-365-copilot/extensibility/workiq-overview) | Public preview; M365 Copilot license and admin consent in Entra; installs as a Copilot CLI plugin |
| ServiceNow: incidents, problems, changes | [ServiceNow MCP Server Console](https://www.servicenow.com/community/now-assist-articles/enable-mcp-and-a2a-for-your-agentic-workflows-with-faqs-updated/ta-p/3373907) (official) or a read-only adapter in `sre-work` | The official one needs Zurich Patch 4+ and a Now Assist Pro Plus / Enterprise Plus SKU. Without it, a custom adapter over the Table API |
| Code, PRs, commits | Official GitHub MCP Server | Ready; the basis for “what I did today” |
| Documentation and runbooks in GitHub | GitHub MCP: file reads and search | Assumed to be markdown in repositories; confirm for GitHub Pages or wikis |
| Splunk alerts | [Splunk MCP Server](https://splunkbase.splunk.com/app/7931) (Splunk Supported) | Phase 2; tools map to Splunk roles |
| The agent’s own sessions | Copilot CLI and Claude Code hooks (`sessionEnd`) | We write them ourselves, a few dozen lines |

Open-source MCP servers exist for ServiceNow too, for example [mcp-server-servicenow](https://github.com/jschuller/mcp-server-servicenow) over the Table API. Use them as references: they can write to any table, while the team needs 2–3 read-only tools.

### Layer C. Ready-made skills and plugins for tracking

- **Rally:** no ready-made skills or plugins found. The closest thing is the curated workflows inside Rally MCP itself; for you they are unavailable while Rally MCP is disabled.
- **Jira:** [Atlassian Skills for Claude](https://www.atlassian.com/ko/partnerships/anthropic/guide) — official, in Claude’s skills directory. Community: the [jira-cli skill](https://github.com/Code-and-Sorts/awesome-copilot-agents) and [JiraGenius](https://www.claudepluginhub.com/plugins/promptclickrun-jiragenius-plugins-jiragenius) for Copilot CLI and Claude Code. Good as structural examples, not for production.

### Layer D. Automation on the tracker side (after moving to Jira)

- [GitHub Copilot for Jira](https://docs.github.com/en/copilot/how-tos/copilot-integrations/integrate-cloud-agent-with-jira): assign the cloud agent to a work item, mention it in a comment, or trigger it on a status transition.
- [Jira Automation](https://www.atlassian.com/blog/development/scale-agent-impact-with-jira-automation) with GitHub Copilot, Cursor, and Claude steps.

This does not replace the toolkit; it closes the “ticket → PR → ticket” loop.

## Ranking the stack options

With Rally MCP disabled, the best option is B: a custom MCP facade plus a skills layer, 25 of 30. Scores are my expert scale of 1–5 (5 = better), not measurements.

| Option | Rally now | Path to Jira | Security and governance | Portability | Speed to adopt | Low maintenance cost | Total /30 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **B. Custom MCP facade `sre-work` + skills** | 5 | 5 | 4 | 5 | 3 | 3 | **25** |
| E. Skills + the same package as a CLI, no MCP | 4 | 4 | 4 | 3 | 4 | 3 | 22 |
| C. Aggregator (StackOne, Composio) + skills | 4 | 4 | 2 | 4 | 4 | 4 | 22 |
| D. Community Rally MCP + skills | 2 | 1 | 2 | 4 | 3 | 1 | 13 |
| A. Official Rally MCP + skills | — | — | — | — | — | — | Disabled |

- **B is the main path.** A narrow set of tools with exact parameters: the agent does not search for an API operation and gets fields wrong less often. Two-phase writes and redaction live in code. Later the same server gets a Jira adapter, and the migration does not touch skills.
- **E is the fallback if the custom MCP is not allowlisted.** The same Python package runs as a CLI, and skills call it through the terminal. Works in Copilot CLI, VS Code agent mode, and Claude Code; not in claude.ai.
- **A — revisit if Rally MCP is turned on.** The `tracker_*` tools then stay; only the adapter changes.
- **Skip C and D:** an external SaaS for the PNR team’s data, and unvetted community code.

Whichever option you pick, adopt one baseline convention: the FormattedID in the branch name and PR title (`US12345-fix-pnr-sync`). Then the link between code and work item does not depend on AI.

## Task 2. Toolkit architecture

The toolkit is a repository where markdown skills are the source of truth, and a build step lays them out in Copilot and Claude formats. Code appears only where determinism is needed.

&#91;embedded content: toolkit layers · clients, packaging, components, MCP\]

Clients install the plugin in their own format; inside every plugin are the same skills, and they reach systems only through MCP.

Six principles:

1. **Skills are the unit of portability.** All behavior lives in SKILL.md files under the open Agent Skills standard. Agents and commands are thin wrappers that point to skills.
2. **A tracker-neutral core.** Skills work with a canonical work item model and the `tracker_*` tools. Rally or Jira specifics live only in the `sre-work` facade’s adapters and the team profile.
3. **A person confirms every write.** Draft → preview → explicit “yes” → write. Never delete, never close other people’s items.
4. **Deterministic work goes into scripts.** PII redaction, field validation, duplicate search, mapping — Python scripts inside the skill. The LLM only extracts and phrases.
5. **Save context.** Short `description` fields in frontmatter, heavy detail in `references/`. The agent loads them only when the skill fires.
6. **One source, two builds.** `dist/` is generated and never edited by hand. Evals are a required part of every PR, like tests.

## Repository layout and packaging

One repository, `sre-ai-toolkit`, in Sabre’s GitHub organization; two plugins are built from it.

```text
sre-ai-toolkit/
├── AGENTS.md                  # shared rules for any agent
├── CLAUDE.md                  # one line: @AGENTS.md
├── toolkit.yaml               # version, component list, packs
├── profiles/pnr-sre.yaml      # tracker: rally|jira, services, required fields
├── server/                    # Python package sre-work: MCP server + CLI
│   ├── pyproject.toml
│   └── src/sre_work/
│       ├── server.py          # MCP: tracker_*, snow_* (stdio)
│       ├── cli.py             # the same from a terminal: option E, hooks, CI
│       ├── model.py           # canonical work item model
│       ├── guard.py           # dry-run tokens, limits, no delete
│       ├── redact.py          # PNR/PII — before any write
│       ├── auth.py            # keys in the OS keychain
│       └── adapters/
│           ├── rally.py       # WSAPI, zsessionid header
│           ├── jira.py        # Jira Cloud REST (phase 3)
│           └── servicenow.py  # Table API, read-only
├── skills/                    # SOURCE OF TRUTH, Agent Skills format
│   ├── _shared/               # work-item.md, profile.md (build copies into each skill)
│   ├── sre-capture-work/SKILL.md
│   ├── sre-log-progress/SKILL.md
│   ├── sre-my-work/SKILL.md
│   └── sre-daily-sweep/SKILL.md
├── agents/work-tracker.md     # → .agent.md and a Claude subagent
├── commands/                  # ticket, log, standup, eod
├── hooks/session-end-worklog.sh
├── mcp/servers.json           # sre-work, GitHub MCP, Work IQ
├── evals/
│   ├── skills/<skill>/cases/*.yaml   # text → expected draft
│   └── server/                       # pytest on recorded API responses
├── build/build.py             # generates dist/
└── dist/
    ├── copilot/   plugin.json ($schema Agent Plugins 1.0), skills/, mcp.json,
    │              com.github.copilot/{agents, hooks, commands}
    └── claude/    .claude-plugin/plugin.json, skills/, agents/, commands/,
                   hooks/hooks.json, .mcp.json
```

The server ships as a Python package from an internal registry (Artifactory or similar). Both plugins’ `mcp.json` launch it locally via `uvx sre-work mcp`. Every engineer uses their own key, so Rally needs no shared service account and no hosting.

**Copilot.** Built per [Agent Plugins 1.0](https://docs.github.com/en/copilot/concepts/customizations/plugins): `plugin.json` with `$schema`, `skills/` and `mcp.json` at the root, agents, hooks, and commands under `com.github.copilot/`. Support is [GA](https://github.blog/changelog/2026-08-12-agent-plugins-1-0-in-vs-code-copilot-cli-and-the-copilot-app) in VS Code, Copilot CLI, the Copilot app, and the SDK, on all plans.

**Distribution in Copilot.** A `marketplace.json` in a Sabre repository: the plugin installs as `sre-toolkit@sabre-sre`. In service repositories, repo defaults go in `.github/copilot/settings.json`. Enterprise managed settings can make the plugin required for the team.

**Claude Code.** Its own format, `.claude-plugin/plugin.json`; Claude Code is [not among](https://blakecrosley.com/blog/agent-plugins-standard) the Agent Plugins 1.0 clients. The `skills/` folder is identical in both formats. VS Code [also understands](https://code.visualstudio.com/docs/agents/reference/agent-plugin-reference) the Claude format, but we do not rely on that for the CLI.

**Three tricky parts of the build script:**

- **Shared files.** A skill must not reference its neighbor via `../`: installed alone, the path breaks. The build copies `_shared/` into each skill’s `references/`.
- **Agents.** `.agent.md` frontmatter and Claude subagents are similar, but MCP tool names in the allowlist differ. The build fills them in from `mcp/servers.json`.
- **Hooks.** Copilot [accepts](https://awesome-copilot.github.com/learning-hub/automating-with-hooks/) PascalCase events and Claude Code’s nested structure, so one `hooks.json` is almost portable. Payload fields still need checking on both platforms.

## Canonical work item model and team profile

One model for every tracker: skills fill it in, and an adapter maps it to Rally or Jira fields.

| Model field | Purpose | Rally (WSAPI) | Jira |
| --- | --- | --- | --- |
| `type` | story / defect / task / spike | HierarchicalRequirement / Defect / Task | Story / Bug / Task, Sub-task |
| `title` | An outcome, not an activity | Name | Summary |
| `context`, `done_criteria` | Why, and when it is done | Description (or an AC custom field, if present) | Description / Acceptance criteria |
| `service` | One of the \~15 PNR business services | Tag or custom field | Component |
| `parent` | Feature or epic | PortfolioItem/Feature | Epic (parent) |
| `state` | Status | ScheduleState / State | Status via a transition |
| `blocked`, `blocked_reason` | Blocker and reason | Blocked, BlockedReason | Flag or a Blocked status |
| `iteration` | Sprint | Iteration | Sprint |
| `estimate` | Optional | PlanEstimate | Story Points |
| `tags` | toil, oncall, incident-followup, automation, request | Tags | Labels |
| `progress` | Progress notes | Notes / Discussion | Comment |
| `source_links` | Where the work came from | Description + Connections (PR) | Remote links |

Work-type tags are not cosmetic. They let the team compute the share of toil and on-call interruptions automatically — input for capacity planning.

The team profile is the only place where concrete names and rules live:

```yaml
team: pnr-sre
tracker: rally                  # rally | jira
history_tracker: null           # rally during dual-run
rally:
  base_url: https://rally1.rallydev.com/slm/webservice/v2.0
  workspace: "<Sabre workspace>"
  project: "PNR SRE"
  keys: keychain                # read-only and full-access keys in the OS keychain
jira:                           # phase 3
  site: "<sabre>.atlassian.net"
  project_key: PNRSRE
servicenow:
  instance: "<sabre>.service-now.com"
  assignment_group: "PNR SRE"
  mode: read-only
services: ["<15 business services>"]
required_fields: [title, type, service, done_criteria, owner]
tags: [toil, oncall, incident-followup, automation, reliability, request]
conventions:
  branch: "{id}-{slug}"
  pr_title: "{id}: {title}"
limits:
  max_items_per_confirmation: 10
```

## MVP: what goes into the first version

The MVP covers four daily scenarios: create, update, see my work, and sweep up the day. The most valuable one is the daily sweep: it pulls work out of code, sessions, and chats with one confirmation a day.

### Skills

| Skill | Trigger | What it does | Tools |
| --- | --- | --- | --- |
| `sre-capture-work` | “create a ticket”, a pasted Teams thread or email, a SNOW incident number | Extracts 1..N drafts, checks duplicates, shows a preview, creates after “yes” | `tracker_search`, `tracker_create`, `snow_get`, Work IQ |
| `sre-log-progress` | “US123 done”, “blocked on DE45”, after a PR merge | Status, comment, blocked + reason, PR link | `tracker_update`, `tracker_comment`, `tracker_link_pr` |
| `sre-my-work` | “what am I working on”, “standup” | My items + iteration + GitHub → yesterday / today / blockers | `tracker_my_items`, `tracker_iteration`, GitHub MCP |
| `sre-daily-sweep` | `/eod`, end of day | Commits and PRs, session log, the group’s incidents, Teams and email for the day → one list of new items and updates | GitHub MCP, Work IQ, `snow_my_incidents`, `tracker_*` |

### MCP facade `sre-work`

Eleven tools, all tracker-neutral. Rally and Jira names live only in `adapters/`.

| Tool | What it does | Writes |
| --- | --- | --- |
| `tracker_whoami` | User, workspace, and project from the profile | No |
| `tracker_search` | Open items by text, service, tags | No |
| `tracker_get` | An item by ID (US, DE, TA) with children and discussion | No |
| `tracker_my_items` | My items by status and iteration | No |
| `tracker_iteration` | The current iteration: items and blockers | No |
| `tracker_create` | 1..N items: `dry_run` → preview and token → `confirm` | Yes |
| `tracker_update` | Status, fields, blocked + reason; same two-phase scheme | Yes |
| `tracker_comment` | A comment (Discussion in Rally) | Yes |
| `tracker_link_pr` | A link to a PR | Yes |
| `snow_my_incidents` | The PNR SRE group’s incidents for a period | No |
| `snow_get` | An incident or problem by number | No |

Three rules are built into the server code, not the prompt:

1. **Writes only with a dry-run token.** The token is bound to the preview’s content and lives a few minutes: the agent cannot write what a person has not seen.
2. **Redaction on every text field** before the API call: passenger names, PNR locators, emails, phone numbers, tokens.
3. **No delete in the code**, and batch operations are capped by the profile limit.

**Rally keys.** Each engineer keeps two keys in the OS keychain: read-only for reads and full-access only for writes, as [Broadcom recommends](https://knowledge.broadcom.com/external/article/98242/wsapi-why-should-we-generate-a-read-onl.html). An API key [does not expire](https://knowledge.broadcom.com/external/article?articleId=10814) and acts as its owner, so rotation and revocation on leaving the team are needed.

### Agents, commands, hook, MCP, instructions

- **Agent `work-tracker`** — a single entry point. It knows the four skills; allowlist: sre-work (tracker writes, ServiceNow reads), GitHub MCP and Work IQ (read-only). In phase 2 — `sprint-assistant` for the EM/SM: iteration hygiene, empty fields, stale items, toil share.
- **Commands `/ticket`, `/log`, `/standup`, `/eod`** — thin wrappers over skills. Prompt files work in VS Code and Visual Studio but [not in Copilot CLI](https://docs.github.com/en/copilot/reference/customization-cheat-sheet); there, skills are called directly.
- **Hook `session-end-worklog`** on `sessionEnd`: records locally the time, folder, branch, and `git diff --stat` in `~/.sre-toolkit/worklog/YYYY-MM-DD.jsonl`. Nothing goes over the network. In phase 2 — a hook on `userPromptSubmitted` that blocks PNR data in prompts.
- **MCP:** sre-work (custom), GitHub MCP, Work IQ; the allowlist applies to local servers too, so sre-work goes on it as well. Admins add them to `allowedMcpServers` in enterprise managed settings; this is [enforced](https://github.blog/changelog/2026-08-06-mcp-allowlists-in-enterprise-managed-settings) in the Copilot app, CLI, and VS Code.
- **`AGENTS.md`** — one screen: team, a link to the profile, conventions, write and redaction rules. Claude Code [reads](https://devops.com/claude-code-adds-agents-md-fallback-cutting-instruction-file-sprawl/) AGENTS.md only when there is no CLAUDE.md, so CLAUDE.md is one line: `@AGENTS.md`.

### Example SKILL.md

```markdown
---
name: sre-capture-work
description: Turn unstructured SRE work (Teams/Outlook threads, ServiceNow
  incidents, the current coding session) into tracker work item drafts, check
  duplicates, and create them after confirmation. Use when the user says
  "create a ticket", "track this", pastes a thread, or gives an INC number.
---

# Capture work into the tracker

## Steps
1. Load the team profile (references/profile.md) and the work item model
   (references/work-item.md).
2. Gather input: pasted text; for an INC number call snow_get; for
   "this session" use the conversation and git status.
3. Extract 1..N items. One item = one outcome. Interrupts and manual ops
   get tag `toil`; incident follow-ups get `incident-followup` + INC link.
4. Classify type and service (must be one of profile.services).
5. Dedup: tracker_search by service + 3 key terms. Likely duplicate →
   propose an update instead of a new item.
6. Call tracker_create with dry_run=true. The server redacts and validates;
   show its preview table to the user as is.
7. Only after an explicit "yes": call tracker_create with the confirm token.
8. Report IDs and links; suggest branch name `{id}-{slug}`.

## Never
- Paraphrase the preview or write without a confirm token.
- Touch items the user did not mention.
```

## Portability across platforms

All logic lives in skills and MCP, and both travel everywhere. Agents, commands, and hooks are wrappers: without them you lose convenience, not functionality.

| Component | Copilot (VS Code, CLI, app) | Claude Code | claude.ai | Cursor, Codex, others |
| --- | --- | --- | --- | --- |
| Skills (SKILL.md) | `.github/skills`, `.claude/skills`, `.agents/skills`, plugin | `.claude/skills`, plugin | Skill upload | `.agents/skills`, Agent Plugins |
| MCP | Yes | Yes | Remote server via a connector | Yes |
| Agents | `.agent.md` | subagents `agents/*.md` | No (project instructions) | Own format |
| Commands | `.prompt.md` (VS Code, Visual Studio) | commands / skills | No | Own format |
| Hooks | `.github/hooks/*.json` (CLI, cloud agent; VS Code in preview) | `hooks/hooks.json` | No | Varies |
| Instructions | `AGENTS.md`, `copilot-instructions.md` | `CLAUDE.md` with `@AGENTS.md` | Project instructions | `AGENTS.md` |

Copilot skill paths follow [GitHub’s documentation](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/add-skills); Claude Code loads skills [only from `.claude/skills`](https://www.ssw.com.au/rules/symlink-agents-to-claude). One limitation of the custom facade: it runs locally (stdio), so it is not available in claude.ai. Making it available there means deploying it remotely with OAuth — not an MVP task.

## The Rally → Jira path

Moving to Jira Cloud changes an adapter in the facade and the profile, not skills: `adapters/jira.py` and `profiles/pnr-sre.yaml`.

1. **Now:** skills call only `tracker_*`, never a Rally name. This is a code-review rule.
2. **A month before the move:** `adapters/jira.py` on the Jira Cloud REST API (JQL search, create, transition, comment) and the same evals against a Jira sandbox.
3. **Dual-run:** the facade reads from both trackers and writes only to Jira: `tracker: jira`, `history_tracker: rally`.
4. **Rovo MCP is optional:** for Confluence search and broader Atlassian context. Writes to the tracker stay with the facade — that is where confirmation and redaction live.
5. **After the move:** Copilot for Jira and Jira Automation to close the “ticket → PR” loop.

Differences the adapter must hide:

- In Jira, status changes through a workflow transition, not a field write: the adapter turns `state` into a transition.
- Required fields in Jira come from the project scheme — move them into the profile’s `required_fields`.
- No adapter can delete — that is a property of the code, not the prompt.

Migrating the data itself is not the toolkit’s job: that is ConnectALL or Atlassian’s migration tooling.

## Rollout plan and metrics

The MVP reaches the whole team in week four. The critical path is not code but week 0: the Rally owner’s consent, the MCP allowlist, security review, and API access depend on people outside the team.

&#91;embedded content: rollout stages · 7 stages, 6 gates\]

Not to time scale: phases 2 and 3 are longer than the weekly stages, and the migration date sets the timing of phase 3.

Metrics — I suggest fixing the targets after measuring a baseline in week 0:

| Metric | How to measure | Target (proposed) |
| --- | --- | --- |
| Drafts accepted without edits | Confirmation log + evals | ≥ 70% |
| Share of items created through the toolkit | `source: toolkit` marker | ≥ 60% after 4 weeks |
| Required fields filled across the iteration | `validate.py` over the whole iteration | ≥ 95% |
| Time to create an item | Before/after measurement with 3 engineers | Several times below baseline |
| Untracked work found | daily-sweep: proposed / accepted | Trend, no target |
| Weekly active users | Hook log or survey | The whole team |

## Check against the four criteria, and risks

The custom facade raised effectiveness and extensibility but lowered speed of adoption: one more week of code and more approvals. Speed is now the weakest criterion.

| Criterion | What delivers it | Weak spot | Rating |
| --- | --- | --- | --- |
| Extensible | New skill = folder + evals + CODEOWNER. New source = an existing MCP or a read-only adapter. New tracker = adapter + profile | The facade is your code; every adapter needs maintenance. Keep the tool set narrow | High |
| Effective | Narrow tools with exact parameters: one call per operation. Dry-run and redaction in code. One confirmation in daily-sweep | Extraction quality depends on the Copilot model; evals verify it | High after evals |
| Fast to adopt | Markdown + one small Python package; everything runs locally, no hosting | Week 0 depends on five owners outside the team: Rally, security, GitHub, M365, ServiceNow | Medium: ≈ 4 weeks if approvals start right away |
| Useful | Extraction from Teams, email, incidents, and sessions, plus field filling. The EM gets toil share and incident-to-follow-up links | If a skill adds steps instead of removing them, the team will drop it | High, provided metrics are tracked |

### Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| AI in Rally was disabled on purpose, and a facade with an API key looks like a workaround | Written consent from the Rally owner and security before development; describe data flows into the Copilot LLM |
| The custom MCP is not allowed on the Copilot allowlist, which covers local servers too | Option E: the same package as a CLI for skills |
| An API key does not expire and acts as its owner | Two keys (read-only and full-access), OS keychain, rotation, revocation when someone leaves the team |
| PNR and personal data reach the LLM and the tickets | `redact.py` in the server + a prompt hook in phase 2; patterns agreed with security |
| Wrong writes: wrong project, duplicates | Dry-run token, dedup, limits, no delete in code |
| Work IQ is in preview; not everyone is licensed | daily-sweep works without it: GitHub, ServiceNow, the hook log, pasted text |
| Maintaining the facade falls on the team | Narrow tool set, contract tests on recorded API responses, an owner in CODEOWNERS |

### Open questions

- [ ] Who disabled AI and MCP in Rally, and why: a security decision, or simply never enabled? A subscription admin enables it in Settings → Subscription → AI.
- [ ] Is a custom local MCP server allowed on the Copilot enterprise allowlist?
- [ ] Does ServiceNow run Zurich with Now Assist Pro Plus / Enterprise Plus — for the official MCP?
- [ ] Will the PNR SRE group get read access to the ServiceNow Table API: an OAuth application or a role for personal accounts?
- [ ] “GitHub docs” — markdown in repositories, GitHub Pages, or wikis?
- [ ] Does every engineer on the team have M365 Copilot, and has admin consent been granted for Work IQ?
- [ ] Where to publish the Python package: an internal PyPI or Artifactory?

## Sources

**Rally**

- [Rally MCP Tools — current tools](https://techdocs.broadcom.com/us/en/ca-enterprise-software/valueops/rally/rally-help/rally/content-reference-mcp-tools.html)
- [Rally Legacy MCP Tools](https://techdocs.broadcom.com/us/en/ca-enterprise-software/valueops/rally/rally-help/reference/ai/enable-a-model-context-protocol--mcp--server-/mcp-tools.html)
- [Enable a Rally MCP Server](https://techdocs.broadcom.com/us/en/ca-enterprise-software/valueops/rally/rally-help/reference/ai/enable-a-model-context-protocol--mcp--server-.html)
- [Requirements to enable MCP in Rally (endpoint)](https://knowledge.broadcom.com/external/article/433691/requirements-to-enable-mcp-in-rally.html)
- [Rally MCP: 4 new tools and endpoint versioning](https://community.broadcom.com/discussion/rally-mcp-server-4-new-tools-added-for-every-persona)
- [Rally MCP in EMEA from 8 April](https://community.broadcom.com/discussion/rally-mcp-server-available-in-emea-on-april-8)
- [OAuth for Rally MCP](https://community.broadcom.com/discussion/new-oauth-login-option-for-rally-mcp-server-coming-may-18)
- [Rally Academy (Rally MCP demo with Claude)](https://academy.broadcom.com/valueops/rally)

**Jira and Atlassian**

- [Atlassian Rovo MCP Server (GitHub)](https://github.com/atlassian/atlassian-mcp-server)
- [Rovo MCP: availability and limits](https://www.atlassian.com/platform/rovo-mcp)
- [sooperset/mcp-atlassian](https://github.com/sooperset/mcp-atlassian)
- [JRASERVER-78874: Jira Data Center MCP Server](https://jira.atlassian.com/browse/JRASERVER-78874)
- [Atlassian and Anthropic: Atlassian Skills, MCP, Claude Agent for Jira](https://www.atlassian.com/ko/partnerships/anthropic/guide)
- [GitHub Copilot cloud agent and Jira](https://docs.github.com/en/copilot/how-tos/copilot-integrations/integrate-cloud-agent-with-jira)
- [Jira Automation with agents](https://www.atlassian.com/blog/development/scale-agent-impact-with-jira-automation)

**GitHub Copilot**

- [Plugins for GitHub Copilot](https://docs.github.com/en/copilot/concepts/customizations/plugins)
- [Agent Plugins 1.0 in VS Code, Copilot CLI, and the Copilot app](https://github.blog/changelog/2026-08-12-agent-plugins-1-0-in-vs-code-copilot-cli-and-the-copilot-app)
- [VS Code: Agent plugin authoring reference](https://code.visualstudio.com/docs/agents/reference/agent-plugin-reference)
- [Adding agent skills for GitHub Copilot](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/add-skills)
- [Copilot customization cheat sheet](https://docs.github.com/en/copilot/reference/customization-cheat-sheet)
- [About hooks for GitHub Copilot](https://docs.github.com/en/copilot/concepts/customizations/hooks)
- [Awesome Copilot: Automating with hooks](https://awesome-copilot.github.com/learning-hub/automating-with-hooks/)
- [MCP allowlists in enterprise managed settings](https://github.blog/changelog/2026-08-06-mcp-allowlists-in-enterprise-managed-settings)

**Claude, standards, context sources**

- [Claude Code: AGENTS.md fallback](https://devops.com/claude-code-adds-agents-md-fallback-cutting-instruction-file-sprawl/)
- [SSW: AGENTS.md and skills for Claude Code and Copilot](https://www.ssw.com.au/rules/symlink-agents-to-claude)
- [Agent Plugins 1.0: one package format for every agent](https://blakecrosley.com/blog/agent-plugins-standard)
- [Microsoft Work IQ](https://learn.microsoft.com/microsoft-365-copilot/extensibility/workiq-overview)
- [StackOne Rally MCP](https://www.stackone.com/connectors/rally/mcp/)
- [rally-mcp (npm)](https://www.pkgstats.com/pkg:rally-mcp)

**Added after the team’s answers**

- [Rally: enabling and disabling AI features for a subscription](https://knowledge.broadcom.com/external/article/400044/rally-how-to-enable-ai-functionality-in.html)
- [Rally: creating an API key](https://knowledge.broadcom.com/external/article?articleId=10814)
- [Rally: why use a read-only key](https://knowledge.broadcom.com/external/article/98242/wsapi-why-should-we-generate-a-read-onl.html)
- [Rally WSAPI: API key and OAuth FAQ](https://knowledge.broadcom.com/external/article/11568/agile-central-wsapi-api-key-and-oauth-c.html)
- [ServiceNow: MCP and A2A in Now Assist (requirements)](https://www.servicenow.com/community/now-assist-articles/enable-mcp-and-a2a-for-your-agentic-workflows-with-faqs-updated/ta-p/3373907)
- [ServiceNow: MCP Server Console release notes](https://www.servicenow.com/docs/r/zurich/release-notes/mcp-server-console-rn.html)
- [mcp-server-servicenow (open source)](https://github.com/jschuller/mcp-server-servicenow)
- [Splunk MCP Server on Splunkbase](https://splunkbase.splunk.com/app/7931)
- [Splunk MCP Server 2.0](https://www.splunk.com/en_us/blog/artificial-intelligence/splunk-mcp-server-2-0.html)
- [Copilot: MCP allowlist enforcement, including local servers](https://docs.github.com/en/copilot/reference/enterprise-administrators/mcp-allowlist-enforcement)
