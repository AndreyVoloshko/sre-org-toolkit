# SRE toolkit

Track the PNR SRE team's work in Rally by talking to GitHub Copilot (in VS Code or the CLI) or Claude Code. You say
"create work items from this thread", "US1234 done, PR #87", "standup" or "/eod". The agent drafts the work, and a
local command-line tool checks it, removes personal data and shows you a preview. Nothing changes in Rally until you
approve.

**For day-to-day use, read the [SRE manual](docs/sre-manual.md).** This README covers installing, where credentials are
stored, team setup and development.

## How it works

```mermaid
flowchart LR
    you(["You"]) --> client["Copilot or Claude Code"]
    client --> skills["Skills and the<br/>work-tracker agent"]
    skills --> sre["sre<br/>(tools/sre.py)"]
    sre -->|"reads, and writes after approval"| rally[("Rally")]
    sre -.->|"reads only"| other["git · gh · ServiceNow"]
    sre --- keys[("OS keychain<br/>API keys")]
    sre --- home[("~/.sre-toolkit<br/>plans and logs")]
```

- **Four skills** tell the agent how to capture work, log progress, write a standup and run the end-of-day sweep. The
  `work-tracker` agent picks the right skill for each request.
- **`tools/sre.py`** does everything that touches Rally. It is a Python 3.11+ program that uses only the standard
  library: there are no packages, servers or MCP servers to install. Each SRE uses their own Rally keys.
- **Every write takes two steps.** `sre plan …` validates and redacts the drafts and saves a signed plan on your
  machine; it writes nothing to Rally. `sre apply <plan-id>` is the only command that writes, and your client asks you
  before running it.

## Requirements

- macOS or Linux. Windows should work but has not been tested.
- Python 3.11 or newer. On macOS `/usr/bin/python3` is 3.9, so use Homebrew's or python.org's `python3.12` or
  `python3.13`.
- git. Also the GitHub CLI, signed in with `gh auth login`, so standups include your pull requests.
- At least one client: VS Code with GitHub Copilot (checked with VS Code 1.125), Copilot CLI, or Claude Code.
- Two Rally API keys: one Read-only and one Full access ([Credentials](#credentials)).

## Install

1. **Clone the toolkit into a folder you'll keep.** The installed skills run `tools/sre.py` from this folder, so don't
   use Downloads or a temporary folder.

   ```bash
   git clone <toolkit repository URL> ~/tools/sre-toolkit
   cd ~/tools/sre-toolkit
   ```

2. **Run the installer** with the Python the toolkit should use. `--dry-run` lists what would change and changes nothing.

   ```bash
   python3.13 install.py --dry-run
   python3.13 install.py
   ```

3. **Store your Rally keys** with `sre auth`. Run it in your own terminal, not through an agent; see
   [Credentials](#credentials).
4. **Check the setup** with `sre doctor`.
5. **Restart** VS Code, Copilot CLI and Claude Code so they load the skills.

The installer prints the full `sre` command: your Python followed by the path to `tools/sre.py`. Agents don't need an
alias, because the installed skills contain the full command. For your own use, add an alias to `~/.zshrc` with the
command the installer printed:

```bash
alias sre='/usr/local/opt/python@3.13/bin/python3.13 ~/tools/sre-toolkit/tools/sre.py'
```

### What install.py changes

The installer changes nothing outside your home folder, needs no admin rights and makes no network calls. It writes
these files:

| Path | What | Used by |
|---|---|---|
| `~/.copilot/skills/sre-capture-work/`, `sre-log-progress/`, `sre-my-work/`, `sre-daily-sweep/` | The four skills | VS Code with Copilot, Copilot CLI |
| `~/.copilot/agents/work-tracker.agent.md` | The work-tracker agent | VS Code with Copilot, Copilot CLI |
| `~/.copilot/hooks/sre-worklog.json` | A hook that records each finished session in your local session log | VS Code with Copilot, Copilot CLI |
| `~/.claude/skills/sre-*/`, `~/.claude/agents/work-tracker.md` | The same skills and agent | Claude Code |
| `~/.claude/settings.json` | Added rules: ask before `sre apply`; allow the read-only `sre` commands; block `sre auth` and reading the keychain or the credentials file. Also the session-end hook. | Claude Code |
| VS Code user `settings.json` | Added `chat.tools.terminal.autoApprove` rules: `sre apply` and `sre auth` always ask first, and read-only `sre` commands run without asking | VS Code |
| `~/.sre-toolkit/config.toml` | Your personal settings: profile, Python, toolkit folder | `sre` |
| `~/.sre-toolkit/install-manifest.json` | A list of what was installed | `uninstall.py` |

- **Your settings are kept.** The installer adds its rules to the settings files and backs up each one first as
  `<file>.sre-backup-<timestamp>`. If your VS Code `settings.json` contains comments, the installer leaves it unchanged
  and prints the rules for you to paste in.
- **Rerun the installer** after `git pull`, after moving this folder, or after changing Python. The skills contain the
  full paths to your Python and to `tools/sre.py`. Rerunning it also removes skills that a newer version no longer
  ships, but only folders the installer created.
- **Options:**
  - `--profile profiles/<team>.toml` picks the team profile; you need it when `profiles/` holds more than one.
  - `--dry-run` lists what would change and changes nothing.
  - `--no-copilot`, `--no-claude` and `--no-vscode` skip one client.
  - `--no-doctor` skips the offline check at the end.

  The installer honours `COPILOT_HOME` and `CLAUDE_CONFIG_DIR`.

## Credentials

All credentials are kept in one place, your operating system's credential store, and you manage them with `sre auth`.
No other file the toolkit writes contains a secret: not the settings, profile, plans, logs or command output.

| OS | Store | What you'll find there |
|---|---|---|
| macOS | Your login keychain | Passwords named "SRE toolkit rally.ro", "SRE toolkit rally.rw" and so on, with service `sre-toolkit` and the key name as the account |
| Windows (untested) | Credential Manager, under Windows Credentials | Generic credentials named `sre-toolkit:rally.ro` and so on |
| Linux with a desktop keyring | Secret Service (GNOME Keyring or KWallet), accessed through `secret-tool` | Items with `service=sre-toolkit` and `account=rally.ro` and so on |
| Linux or WSL without a keyring | `~/.sre-toolkit/credentials.toml` | A file only you can read (mode 600), in a folder only you can open (mode 700) |

The toolkit picks the store automatically. To use the file store instead, set `backend = "file"` under `[credentials]`
in `~/.sre-toolkit/config.toml`, or export `SRE_CREDENTIALS_BACKEND=file`.

| Key | What it is | Used for |
|---|---|---|
| `rally.ro` | Rally API key, **Read-only** | Every read, and preparing plans |
| `rally.rw` | Rally API key, **Full access** | `sre apply` only |
| `snow.user` and `snow.password`, or `snow.apikey` | ServiceNow sign-in, needed only when ServiceNow is enabled in the profile | `sre snow …`, which only reads |
| `toolkit.plan_key` | The key that signs plans | Created automatically on first use; you never enter it |

Create the Rally keys under your profile in Rally → API Keys
(`https://rally1.rallydev.com/login/accounts/index.html#/keys`). If the page refuses, a subscription admin has turned
API keys off; ask them.

```bash
sre auth                          # asks for each key with hidden input, checks Rally keys with Rally, saves them
sre auth status                   # which keys are set and where they come from, never the values
sre auth status --check           # also asks Rally who each key belongs to
sre auth set rally.rw             # replace one key
op read "op://Private/Rally/rw" | sre auth set rally.rw --stdin    # pipe a key in from a password manager
sre auth delete rally.rw          # remove one key
```

**Keep keys away from agents.** Run `sre auth` yourself, in a terminal. It reads keys only from a hidden prompt or from
`--stdin`, never from the command line, so they don't end up in your shell history. The skills tell agents never to run
it and never to ask for keys. The installer also adds rules to each client:

- **Claude Code** blocks the agent from running `sre auth`, reading `~/.sre-toolkit/credentials.toml`, and running
  `security find-generic-password` or `security dump-keychain`.
- **VS Code** asks for your approval before every `sre auth`. VS Code can only ask, not block, so decline if an agent
  tries it.
- **Copilot CLI** asks before shell commands by default. The installer adds no rules for it, so decline there too.

**Environment variables override the store**, for CI and scripts: `SRE_RALLY_KEY_RO`, `SRE_RALLY_KEY_RW`,
`SRE_SNOW_USER`, `SRE_SNOW_PASSWORD`, `SRE_SNOW_API_KEY` and `SRE_PLAN_KEY`. When one is set, `sre auth status` shows
`env` as the source.

**Rotate and revoke your keys.** Rally API keys don't expire, and anything done with them is done as you. To rotate a
key, create a new one in Rally, run `sre auth set rally.rw` (or `rally.ro`), then delete the old key in Rally. When you
leave the team, delete both keys in Rally and run `python3.13 uninstall.py --purge`.

On macOS you can see the entries in Keychain Access by searching for "SRE toolkit". Each value is stored base64-encoded
(`b64:…`). That is only an encoding, not encryption; the keychain is what protects the keys.

## Local files

Everything else the toolkit keeps is in `~/.sre-toolkit/`, a folder only you can open. Set `SRE_HOME` to use a
different folder.

| Path | What it holds | How long it's kept |
|---|---|---|
| `config.toml` | Your settings: profile, Python, repositories to scan, CA bundle, apply dialog | Until you change it |
| `plans/` | Plans that are prepared, and applied plans with their results | 14 days |
| `worklog/` | The session log written by the session-end hooks: time, client, folder, repository, branch, commit, diff size and item IDs from the branch name. It never stores conversation text. | 14 days |
| `audit.jsonl` | One line per write and per `sre auth set` or `sre auth delete`: when, who, plan, item ID and field names, never values | Until you delete it |
| `state.json` | When the last end-of-day sweep ran, and the items it carried over | Until the next sweep |
| `cache.json` | Rally lookups: workspace, project, iteration, key owner | An hour to a day |
| `install-manifest.json` | What `install.py` installed | Until you uninstall |
| `credentials.toml` | Your keys, only when the file store is used | Until you delete them |

## Team setup: the profile

One person does this once, after the Rally project, workflow and key FEAs/TFs exist. Everyone else gets the result with
`git pull`.

[`profiles/pnr-sre.toml`](profiles/pnr-sre.toml) is the only file with Rally names in it. Until the values a command
needs are filled in, it refuses to touch Rally: the shipped file holds `<placeholders>`.

1. **Run `sre discover`.** While the workspace and project are still placeholders, it lists the workspaces and projects
   your key can see. Fill those two in and run it again: it then prints the type prefixes, workflow states, tags and
   open FEAs/TFs.
2. **Fill in the profile** using the table below.
3. **Run `sre doctor`.** It checks every setting against Rally.
4. **Commit the profile.** `sre` reads the profile each time it runs, so teammates only need `git pull`, not a
   reinstall.

| Setting | Where to get it |
|---|---|
| `rally.workspace`, `rally.project` | `sre discover` lists the workspaces and projects while these are placeholders |
| `[rally.types]` | `sre discover` prints the block. The FEA and TF entries are guesses until you replace them |
| `[states.story]`, `[states.defect]`, `[states.task]` | Your workflow. `sre discover` prints the allowed ScheduleState and State values |
| `services` | The team's 15 or so PNR business services |
| `tags` | Work-type tags. They must already exist in Rally; the toolkit never creates tags |
| `[[parents]]` | Your key FEAs and TFs. Stories can attach only to the lowest portfolio level, which `discover` marks |
| `[rally.service]` | `tag` (the default), or a custom `field` such as `c_BusinessService` |
| `[rally.defaults.*]` | Fixed values for fields your workspace makes required. `doctor` lists those fields |
| `[servicenow]` | `enabled = true`, plus the instance and assignment group, once your account can reach the Table API |

## Updating and uninstalling

```bash
git pull && python3.13 install.py      # update, then reinstall the skills
python3.13 uninstall.py --dry-run      # list what would be removed
python3.13 uninstall.py                # remove the skills, agent, hook and client rules; keep ~/.sre-toolkit and your keys
python3.13 uninstall.py --purge        # also delete ~/.sre-toolkit and your stored keys
```

`git pull` alone updates the CLI, the team profile, the redaction rules and the M365 prompt, because those run from this
folder. The skills, agent, hook and approval rules are copies in each client's folder, so they change only when
`install.py` runs again.

`sre doctor` reports both situations:

- **`updates`** runs `git fetch` and warns when the branch you track has new commits. It never pulls. `--offline`
  skips this check.
- **`clients`** warns when the installed skills, agent, hook or client rules no longer match this folder, for example
  after a `git pull` without `install.py`, or after someone removed one of the installer's rules from a client's
  settings.

### Releasing an update

1. **Host the repository where SREs can reach it.** It needs a shared Git remote; SREs clone and pull from it.
2. **Bump the version** in `tools/sre_work/__init__.py` (`__version__`) and run `python3.13 -m unittest`.
3. **Release on a branch SREs track.** If they track `main`, every merge reaches them at their next pull. A `stable`
   branch that you merge into only for releases gives them tested versions only.
4. **Tell the team.** `sre doctor` also shows them that a newer version is available.
5. **Keep the CLI compatible with the previous skills.** An SRE who pulls but doesn't rerun `install.py` runs the new
   CLI with the old skills until they do.

## What protects Rally and your data

- **Your approval is needed twice.** The agent shows you the plan preview unchanged and acts only on an explicit yes to
  that plan's ID. Then your client asks before running `sre apply`: through the installer's rules in Claude Code and VS
  Code, and by default in Copilot CLI. If you set `apply_dialog = true`, `sre apply` also needs a click in a native
  macOS dialog. The [manual](docs/sre-manual.md#8-reading-and-approving-a-plan) covers this.
- **Plans are checked again when applied.** `sre apply` refuses a plan that:
  - is older than 15 minutes,
  - was already applied,
  - changed after the preview (plans are HMAC-signed),
  - was made with someone else's key,
  - or still contains personal data.
- **Personal data is replaced** with `[REDACTED:<kind>]`: PNR locators, GDS passenger names, email addresses, phone,
  ticket and card numbers, passport (DOCS) data and tokens. This happens before anything is written, and to Rally and
  ServiceNow text before the agent sees it. The patterns are in
  [`tools/sre_work/redact.py`](tools/sre_work/redact.py) and the test cases in
  [`tests/fixtures/redaction_corpus.json`](tests/fixtures/redaction_corpus.json). Agree any change with security.
- **Nothing gets deleted.** The HTTP client can only send GET and POST requests, and a test enforces this. The toolkit
  never creates tags.
- **The network is limited.** `sre` connects only to the Rally host and, if enabled, the ServiceNow host named in the
  profile, and only over HTTPS. GitHub data comes through your own `gh`.
- **Every write is logged** in `~/.sre-toolkit/audit.jsonl`, with field names only, never values.

## Troubleshooting install and credentials

| Symptom | Fix |
|---|---|
| `Python 3.11 or newer is required` | Run `install.py` with `python3.12` or `python3.13`, not `/usr/bin/python3` |
| The skills don't appear | Restart the client. Rerun `install.py` after `git pull` or after moving the folder. In VS Code, use agent mode |
| The VS Code rules weren't added | Your `settings.json` has comments. Paste in the rules the installer printed |
| `Rally read-only API key is not set` | Run `sre auth` in your own terminal |
| `Keychain read failed … User interaction is not allowed` | The login keychain is locked, which is common over SSH. Run `security unlock-keychain` |
| `TLS error … certificate verify failed` | A corporate proxy re-signs TLS traffic. Set `ca_bundle` under `[network]` in `~/.sre-toolkit/config.toml`, or export `SSL_CERT_FILE` |
| `Not authorized to perform action` on apply | `rally.rw` holds a read-only key. Run `sre auth set rally.rw` with a Full access key |
| `The team profile is not filled in yet` | See [Team setup](#team-setup-the-profile) |

For problems in daily use, see the [manual's troubleshooting](docs/sre-manual.md#14-when-something-goes-wrong).

## Documentation

- [SRE manual](docs/sre-manual.md): daily use, approving plans, notes for each client
- [M365 Copilot handoff](handoff/m365-copilot.md): turn Teams threads and Outlook emails into drafts
- [Architecture](docs/architecture.md) and [MVP specification](docs/mvp-spec.md): the design this was built from
- [Build decisions](docs/superpowers/specs/2026-11-25-sre-toolkit-mvp-design.md): what changed from the spec, and why
- [AGENTS.md](AGENTS.md): rules for agents that change this repository

## Development

```bash
python3.13 -m unittest                            # about 250 tests, no network; Python 3.11+ (run on 3.12 to 3.14)
python3.13 evals/score.py --results evals/results # extraction evals; see evals/capture/README.md
```

- `tools/sre_work/`: the CLI, Rally and ServiceNow adapters, plans, redaction, credentials.
- `skills/`: the source of truth for the skills. `_shared/` is copied into each skill's `references/` folder.
- `agents/`, `hooks/`, `handoff/`: the agent, the hooks and the M365 handoff prompt.
- `profiles/`: team profiles.
- `tests/`: the tests, including an in-memory Rally in `tests/fake_rally.py`.
- `evals/`: the extraction evals.

Rules for agents changing this repository are in [AGENTS.md](AGENTS.md).

Some behaviour has only been tested against recorded or fake responses until the first run on your Rally:

- the `PullRequest` field names,
- looking up the workspace by name,
- `IDPrefix` on type definitions,
- Windows Credential Manager.

`sre doctor` checks the first three against your subscription.
