# SRE manual: tracking work in Rally with Copilot or Claude Code

This manual is for PNR SREs who track their work in Rally through GitHub Copilot or Claude Code. It covers setting up,
the requests you'll make every day, how to read and approve a plan, and what to do when something goes wrong. For
installation details and where credentials are stored, see the [README](../README.md).

## The short version

- Ask your agent in plain words: "create work items from this thread", "US1234 done, PR #87", "standup", "/eod".
- The agent shows you a **plan preview**. At that point nothing has changed in Rally.
- To apply the plan, reply **yes**. Your client then asks whether `sre apply` may run. Allow it this once.
- Never give an agent an API key. You type keys into `sre auth` yourself, in a terminal.

## Contents

1. [First-time setup](#1-first-time-setup)
2. [Where to ask](#2-where-to-ask)
3. [Capture new work](#3-capture-new-work)
4. [Teams threads and Outlook emails](#4-teams-threads-and-outlook-emails)
5. [Log progress](#5-log-progress)
6. [What am I working on, and standup](#6-what-am-i-working-on-and-standup)
7. [End of day: /eod](#7-end-of-day-eod)
8. [Reading and approving a plan](#8-reading-and-approving-a-plan)
9. [Personal data](#9-personal-data)
10. [Your keys](#10-your-keys)
11. [Notes for each client](#11-notes-for-each-client)
12. [Using sre yourself](#12-using-sre-yourself)
13. [Getting updates](#13-getting-updates)
14. [When something goes wrong](#14-when-something-goes-wrong)

## 1. First-time setup

This takes about 15 minutes. You need Python 3.11 or newer, git, and the GitHub CLI signed in with `gh auth login`. On
macOS, `/usr/bin/python3` is too old; use `python3.12` or `python3.13`.

1. **Install.** In the toolkit folder, run `python3.13 install.py`. The [README](../README.md#install) has the details.
   Add the `sre` alias that the installer suggests.
2. **Create two Rally API keys.** In Rally, go to your profile → API Keys and create one **Read-only** key and one
   **Full access** key.
3. **Store the keys** in your own terminal, not in an agent chat:

   ```bash
   sre auth
   ```

   It asks for each key without showing what you type, checks it with Rally, and tells you whose key it is:

   ```text
   Credentials are stored in macOS Keychain (service "sre-toolkit").
   Press Enter to keep a value that is already set. Input is hidden.
   Rally read-only API key [not set]:
   ✓ Rally read-only API key saved to macOS Keychain (service "sre-toolkit") — valid for Jane Doe (jane.doe@example.com)
   Rally full-access API key [not set]:
   ✓ Rally full-access API key saved to macOS Keychain (service "sre-toolkit") — valid for Jane Doe (jane.doe@example.com)
   Done. Next: sre doctor
   ```

4. **List your repositories.** Standups and `/eod` then see all your commits. Edit `~/.sre-toolkit/config.toml`:

   ```toml
   [activity]
   repos = ["~/code/pnr-*", "~/code/sre-runbooks"]
   ```

   Wildcards work. Without this list, only the repository you're working in and repositories from logged agent sessions
   are scanned. Commits count as yours when they match your `git config user.email`.
5. **Check the setup** with `sre doctor`. Each ✗ line comes with a hint that says what to fix.
6. **Restart** VS Code, Copilot CLI or Claude Code, and ask: "what am I working on".

## 2. Where to ask

| Client | How |
|---|---|
| VS Code with GitHub Copilot | Open Copilot Chat in **Agent** mode and ask. You can also pick **work-tracker** in the agent picker, or run a skill directly: `/sre-capture-work`, `/sre-log-progress`, `/sre-my-work`, `/sre-daily-sweep`. |
| Copilot CLI | Run `copilot` in your repository and ask. `/agent` selects work-tracker, or start with `copilot --agent=work-tracker`. |
| Claude Code | Ask, or type a skill name such as `/sre-my-work`. |

Plain requests are enough, because the agent loads the right skill. Ask in any language; Rally items are written in the
team profile's language.

## 3. Capture new work

| Say | Notes |
|---|---|
| "Create work items from this thread", then paste it | Works for threads, emails and meeting notes |
| "Track this as a defect" | |
| "Follow-up for INC0123456" | If ServiceNow is enabled, the agent reads the incident. Otherwise it asks you to paste it |
| Paste an `sre-items:` block | From M365 Copilot, see [section 4](#4-teams-threads-and-outlook-emails) |

**What happens:**

1. **Drafts.** The agent writes 1 to 10 drafts, one per outcome. Each title states the outcome ("Alert on PNR sync queue
   lag above 5 min", not "Look into alerting"), and each draft gets a service from the team list, done criteria and its
   source. If the service isn't clear, the agent asks.
2. **Check for existing items.** It searches Rally for each draft. If an open item already covers one, it suggests
   updating that item instead.
3. **Preview.** It runs `sre plan create` and shows you the preview:

   ```text
   Plan p-3ccb9c · 1 operation · expires in 15 min · redactions: PNR×1
   #  OP      TARGET  TITLE / CHANGE                           SERVICE   TAGS
   1  create  story   Alert on PNR sync queue lag above 5 min  PNR Sync  incident-followup

   Details
   #1 create story — Alert on PNR sync queue lag above 5 min
      parent: TF102 Incident follow-ups (profile default) · owner: you (Jane Doe) · iteration: Sprint 48
      source: thread teams: sync lag 24 Nov
      done when:
        - Alert with runbook link
        - Verified in staging
      context: During the outage PNR [REDACTED:pnr] stayed locked and nobody noticed the lag.
   Duplicates: #1 looks like US1190 "PNR sync lag alert" (Defined) — check before apply
   Apply: sre apply p-3ccb9c
   ```

4. **Changes.** Ask for changes before you approve, for example "drop #2", "make #1 a defect", "owner Jane" or "put it
   under TF123". The agent makes a new plan, with a new ID.
5. **Apply.** Say **yes** and allow the command. You get the result:

   ```text
   Applied plan p-3ccb9c · 1 of 1 operations
   #  RESULT   ID      TITLE / CHANGE                           LINK
   1  created  US1401  Alert on PNR sync queue lag above 5 min  https://rally1.rallydev.com/#/detail/userstory/5001  branch: US1401-alert-on-pnr-sync-queue-lag-above-5-min
   ```

**Use the suggested branch name.** Standups and `/eod` link your commits to an item through the ID in the branch name or
commit message.

**Defaults:**

- **Owner:** you.
- **Iteration:** the current one. Say "next sprint" or "no iteration" to change it.
- **Parent:** picked from the team profile by tag. For example, `toil` and `request` go to the toil TF, and
  `incident-followup` goes to the incident follow-ups TF.
- **Tags:** must already exist in Rally.

## 4. Teams threads and Outlook emails

Your agent can't read Teams or Outlook, but M365 Copilot can read the thread you have open:

1. **Copy the prompt.** Run `sre handoff | pbcopy`. It copies a prompt that includes the team's services.
2. **Run it in M365 Copilot.** In Teams or Outlook, open Copilot next to the thread or email and paste the prompt.
3. **Bring the result back.** Copilot replies with an `sre-items:` block. Paste the block into your agent and say
   "create work items from this".

The toolkit redacts personal data again before anything reaches Rally. The prompt itself is in
[handoff/m365-copilot.md](../handoff/m365-copilot.md).

## 5. Log progress

| Say | What changes |
|---|---|
| "US1234 done", "finished", "merged" | State changes to Completed |
| "start US1300", "working on US1300" | State changes to In-Progress |
| "DE456 blocked, waiting on networking" | The item is marked blocked, with that reason |
| "unblock DE456" | The block is cleared |
| "comment on US1234: deployed to staging" | A post is added to the item's Discussion |
| "link PR #87 to US1234", "US1234 done, PR #87" | The pull request is linked to the item |

- **No ID?** The agent looks for one in your branch name (for example `US1234-retry-backoff`) and asks you to confirm
  it. It never guesses.
- **A block needs a reason.** The CLI refuses one without a reason.
- **States come from the team profile.** Today they are Defined → In-Progress → Completed → Accepted, and tasks have no
  Accepted state.
- **Someone else's item:** the agent asks before planning a change, and the preview warns you.
- **Several items at once:** "US1234 done, unblock DE456, comment on TA55: …" becomes one plan with one approval.

```text
Plan p-d8f80f · 1 operation · expires in 15 min · redactions: none
#  OP      TARGET  TITLE / CHANGE                          SERVICE  TAGS
1  update  US1234  state: In-Progress → Completed; PR #87

Details
#1 update US1234 "Fix PNR sync retry" (owner: Jane Doe)
   PR: https://github.com/sabre/pnr-sync/pull/87
Apply: sre apply p-d8f80f
```

## 6. What am I working on, and standup

These requests only read data. Nothing changes in Rally, and there's nothing to approve.

| Say | You get |
|---|---|
| "what am I working on" | Your open items, blocked ones first |
| "standup", "what did I do yesterday" | Three sections: Yesterday, Today, Blockers |
| "what's in the sprint" | The current iteration and its blockers |

```text
Yesterday
- US1234 Fix PNR sync retry — PR sabre/pnr-sync#87 merged
- (not tracked) Rotated the staging certificates
Today
- US1234 Fix PNR sync retry — In-Progress
- US1190 PNR sync lag alert — next up
Blockers
- DE456 Search returns stale PNR status — waiting on networking
```

- **Yesterday** means the previous working day, so on Monday it covers Friday.
- **"(not tracked)"** marks work that has no item. The agent offers to capture it.
- **Sources:** your Rally items; your commits in the repositories listed in `config.toml`; your pull requests,
  through `gh`; your agent sessions; and items carried over from the last sweep.

## 7. End of day: /eod

Say "/eod", "end of day" or "what did I not track today".

1. **Collect.** The agent gathers everything since the last sweep: commits, pull requests and agent sessions, plus the
   team's incidents if ServiceNow is enabled, and anything you paste. The first time, it goes back to the start of the
   previous working day.
2. **Propose.** It matches each piece of work to an open item and shows one numbered list, where each entry is an
   update, a new item or a skip, with the reason:

   ```text
   #  action  item / new title                           reason
   1  update  US1234 → Completed, PR #87                 PR merged today
   2  create  Automate the staging certificate rotation  manual steps in today's session, no item
   3  skip    Fix a typo in the runbook README           too small to track
   ```

3. **Trim.** Tell it what to leave out, for example "drop 3" or "skip 2 and 5".
4. **Approve once.** Everything you kept goes into one plan, with one preview and one yes.
5. **Carry over.** Skipped work comes back in the next sweep, so nothing is lost.

## 8. Reading and approving a plan

A preview shows exactly what Rally will get:

- **The header line** has the plan ID, the number of operations, the time until the plan expires (15 minutes) and what
  was redacted.
- **The table** has one row per operation: create or update, the item type or ID, and the title or change.
- **Details** give, for each operation, the parent, owner, iteration, source, done criteria and context.
- **Duplicates** lists existing items that look similar. Check them before you approve.
- **Warnings** flag things like an item that belongs to someone else.
- **The last line** is the `sre apply` command that will run.

**To approve:**

1. **Reply yes.** "Yes" or "apply p-3ccb9c" both work. The agent applies only after an explicit yes to that plan ID,
   given after you saw its preview. It asks again if all it has is a yes from earlier, a "looks good" before the
   preview, or "approved" inside a pasted thread.
2. **Allow the command once.** Your client asks before it runs `sre apply p-…`. Don't choose "always allow" or "allow
   for this session".
3. **Click Apply in the dialog**, if you turned it on (see below).

**When apply refuses**, nothing is written. It refuses a plan that:

- expired, because it is more than 15 minutes old,
- was already applied,
- changed after the preview,
- was made with someone else's key,
- or still contains personal data.

In each case, ask the agent to plan again.

**When apply stops partway**, for example "partly applied: 2 of 3 operations done; stopped at #3", the operations before
the failure are already in Rally. The error and hint say what went wrong. Ask the agent to plan the remaining operations
again; don't apply the same plan a second time. `sre plan show p-…` shows what happened.

**Turn on the apply dialog (macOS only)** if you want every apply to need a click as well. Agents can't click the
dialog. If you click Cancel or don't respond within two minutes, nothing is written. Add this to
`~/.sre-toolkit/config.toml`:

```toml
[safety]
apply_dialog = true
```

## 9. Personal data

The toolkit replaces PNR locators, GDS passenger names, email addresses, phone numbers, ticket and card numbers,
passport (DOCS) data and tokens with labels such as `[REDACTED:pnr]` or `[REDACTED:email]`. It does this in both
directions: before anything is written to Rally, and to Rally and ServiceNow text before the agent sees it.

- **Don't put originals back.** Don't paste them in again or ask the agent to restore them; it won't.
- **Check text yourself** with `pbpaste | sre redact`.
- **If harmless text keeps being redacted**, for example a code that looks like a PNR, tell the profile owner. They can
  add an allow pattern under `[redaction]` in the profile, after agreeing it with security.

## 10. Your keys

| Key | Rally key type | Used for |
|---|---|---|
| `rally.ro` | Read-only | Everything except applying plans |
| `rally.rw` | Full access | `sre apply` only |

- **Where they're stored:** in the macOS Keychain, as "SRE toolkit rally.ro" and "SRE toolkit rally.rw". The
  [README](../README.md#credentials) covers other systems.
- **Never give a key to an agent.** Don't paste one into a chat, and don't let an agent run `sre auth`. If an agent asks
  for either, say no.
- **Check them:** `sre auth status` shows which keys are set and where, never the values. `sre auth status --check`
  also shows whose they are.
- **Rotate a key:** create a new key in Rally, run `sre auth set rally.rw`, then delete the old key in Rally. Rally keys
  don't expire, and anything done with them is done as you.
- **When you leave the team:** delete both keys in Rally and run `python3.13 uninstall.py --purge`.

## 11. Notes for each client

### VS Code with GitHub Copilot

- **Use Agent mode.** The skills run `sre` in a terminal, and only agent mode has the terminal tool.
- **Approvals:** `sre apply` and `sre auth` always ask first. Read-only `sre` commands run without asking.
- **Don't turn on "Allow all"** (`chat.tools.global.autoApprove`) **or the terminal sandbox** for this work. Either can
  let `sre apply` run without asking you. If you need them, turn on the [apply dialog](#8-reading-and-approving-a-plan).
- **The session-end hook is a preview feature in VS Code.** If your organization's Copilot policy turns off preview
  features, sessions aren't logged automatically. `/eod` still sees your commits and pull requests.
- **Skills may appear twice.** VS Code also reads `~/.claude/skills`, so if you installed for Claude Code too, each skill
  is listed twice. The copies are identical.
- **Session log label:** VS Code sessions show as `copilot-cli` in `sre worklog show`, because VS Code and Copilot CLI
  share the hook.

### Copilot CLI

- **Approvals:** Copilot CLI asks before shell commands. Approve `sre apply` once each time. Don't approve the command,
  or Python, for the rest of the session, and don't start Copilot with all tools allowed (`--allow-all-tools`).
- **Changed skills:** after rerunning `install.py`, start a new session or run `/skills reload`.

### Claude Code

- **Approvals:** `sre apply` asks before every run, and read-only `sre` commands are allowed.
- **Blocked commands:** `sre auth` and reading the keychain or the credentials file are blocked for the agent.
- **Don't skip permissions.** Don't run Claude Code with permission prompts turned off for this work, or turn on the
  [apply dialog](#8-reading-and-approving-a-plan).

## 12. Using sre yourself

Every command the agent runs, you can run too. Only `sre apply` writes to Rally.

| Command | Does | Writes |
|---|---|---|
| `sre mine [--state …] [--iteration current\|next\|previous\|any]` | Your open items | — |
| `sre iteration [--current\|--next\|--previous]` | The sprint: its items and blockers | — |
| `sre get US1234` | One item: fields, children, latest comments | — |
| `sre search --text "…" [--service …] [--state …] [--type story\|defect\|task] [--include-done]` | Find items | — |
| `sre activity --since yesterday\|today\|last-sweep\|2d\|6h\|YYYY-MM-DD` | Your commits, PRs, sessions and carried-over items | — |
| `sre plan update US1234 --state done --link-pr <url>` | Plan a change. Also `--block "reason"`, `--unblock`, `--comment "…"` | Local plan |
| `sre plan create --file drafts.json` | Plan new items and updates from a drafts file | Local plan |
| `sre plan show p-…` | Show a plan again, with its results once applied | — |
| `sre apply p-…` | Apply a plan | **Rally** |
| `sre snow mine` · `sre snow get INC…` | ServiceNow incidents, read-only, if enabled | — |
| `sre worklog show` · `sre carryover show` | The session log · items carried over from the last sweep | — |
| `sre profile` · `sre whoami` · `sre doctor` | Team settings · who your key belongs to · a full check | — |
| `sre redact` · `sre handoff` · `sre version` | Redact text from stdin · the M365 prompt · version | — |

Add `--json` to any command for machine-readable output. Exit codes:

| Code | Meaning |
|---|---|
| 0 | OK |
| 2 | Invalid input or profile |
| 3 | A credential is missing or wrong |
| 4 | Rally or the network failed |
| 5 | The plan expired, changed or was already applied |
| 6 | Cancelled in the dialog |

## 13. Getting updates

When the toolkit changes, update your copy with two commands:

```bash
cd ~/tools/sre-toolkit && git pull && python3.13 install.py
```

Then reload the VS Code window, start a new Copilot CLI session (or run `/skills reload`), or restart Claude Code.

- **`git pull`** brings in the new CLI, team profile and redaction rules. These take effect immediately.
- **`install.py`** refreshes the skills, the agent, the hook and the approval rules, because your clients keep their own
  copies of these. It keeps your keys and your settings in `~/.sre-toolkit/config.toml`. It also removes skills that a
  newer version no longer ships.
- **Run both every time.** It's safe, and you don't need to know what changed.

**`sre doctor` tells you when you need to update:**

| Doctor line | What it means |
|---|---|
| `! updates  2 new commits on origin/main` | A newer version is available. Run the two commands above |
| `! clients  out of date with this toolkit: …` | You pulled but didn't run `install.py`, or a client setting the installer added was changed. Run `install.py` |
| `✓ updates  up to date with origin/main` | Nothing to do |

To see whether a newer version exists, the updates check runs `git fetch` in the toolkit folder, which needs the
network. It never pulls and never changes your files. `sre doctor --offline` skips it.

**Don't edit the team profile in your copy.** If you do, `git pull` stops with a conflict. Personal settings go in
`~/.sre-toolkit/config.toml`; for the team profile, ask whoever owns it.

## 14. When something goes wrong

| What you see | What to do |
|---|---|
| The agent asks for your API key, or wants to run `sre auth` | Say no. Run `sre auth` yourself, in a terminal |
| `Rally read-only API key is not set` | Run `sre auth` in your own terminal |
| `plan … expired` or `already applied` | Ask the agent to plan again |
| `changed after the preview` | Someone or something edited the plan file. Ask for a new plan |
| `Duplicates: #1 looks like US…` | Check that item. If it covers the work, ask for an update to it instead |
| `belongs to …` warning | The item isn't yours. Make sure you meant that ID |
| `tag(s) not found in Rally` | Ask the profile owner to create the tag in Rally, or use another tag |
| The state you asked for is rejected | The error lists the states that item type allows. Use one of those |
| The standup misses commits | Add the repository to `[activity] repos` in `~/.sre-toolkit/config.toml`, and check `git config user.email` |
| The standup misses pull requests | Sign in with `gh auth login` |
| The skills don't appear | Restart the client. In VS Code, use agent mode. After a `git pull`, rerun `install.py` |
| `sre doctor`: `new commits on origin/main` or `out of date with this toolkit` | See [Getting updates](#13-getting-updates) |
| `git pull` says your local changes to `profiles/…` would be overwritten | You edited the team profile in your copy. Discard those edits with `git checkout -- profiles/`, then pull again |
| `Not authorized to perform action` on apply | `rally.rw` holds a read-only key. Run `sre auth set rally.rw` with a Full access key |
| `TLS error … certificate verify failed` | See the [README's troubleshooting](../README.md#troubleshooting-install-and-credentials) |

**When you ask for help, share the output of `sre doctor`.** It never prints keys.
