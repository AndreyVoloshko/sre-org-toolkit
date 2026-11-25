# SRE toolkit MVP — build design

Nov 25, 2026 · approved in chat the same day

This note records how the MVP gets built. The source of truth for *what* gets built is
[`docs/mvp-spec.md`](../../mvp-spec.md) (option E from [`docs/architecture.md`](../../architecture.md)).
Everything in the spec stands unless this note changes it.

## Intent

Tracking SRE work in Rally should take seconds, and nothing from chats, emails, incidents, or
coding sessions should get lost. Engineers talk to Copilot or Claude Code; a local script does
the deterministic work (validation, redaction, plans, API calls). The interface stays
tracker-neutral so the Jira Cloud move swaps an adapter, not the skills.

## Approach

Option E, decided on 24 Nov: four skills plus a standard-library Python CLI in this repository,
no MCP servers, no hosting, no package installs. The MCP facade (option B) is ruled out by the
Copilot allowlist; aggregators and community servers are ruled out by data handling.

## Changes to the spec (approved 25 Nov)

1. **`sre auth` is the single place for credentials** (replaces D2's "no keychain" and D3's
   plain file as the default).
   - Prompts without echo, or reads one secret from `--stdin` (pipe from a password manager).
   - Validates Rally keys against WSAPI before storing; warns if the read-only and
     full-access keys belong to different users.
   - Backends: macOS Keychain (`/usr/bin/security`), Windows Credential Manager (`ctypes`),
     Linux Secret Service (`secret-tool`); fallback `~/.sre-toolkit/credentials.toml`, mode 600.
   - Resolution order: environment variables (`SRE_RALLY_KEY_RO`, `SRE_RALLY_KEY_RW`, …) →
     the configured backend.
   - Refuses to run without a terminal, so an agent cannot drive it. Skills and `AGENTS.md`
     tell agents never to run it; Claude Code gets deny rules for it and for reading the store.
2. **Profile placeholders plus discovery.** Workspace, project, workflow states, FEA/TF
   parents, services, and tags are settings in `profiles/pnr-sre.toml`. `sre discover` lists the
   workspace's real ID prefixes, state values, tags, and open portfolio items; `sre doctor`
   checks the profile against them.
3. **Pinned interpreter.** `install.py` writes the absolute path of the Python 3.11+ that ran it
   into the skills, agent, hooks, and approval rules (`/usr/bin/python3` on macOS is 3.9).
4. **Signed plans.** A plan carries an HMAC-SHA256 made with a random key kept in the same
   credential store; `apply` refuses a plan whose content changed after the preview. Opt-in:
   `apply` shows a native confirmation dialog listing the operations (macOS).
5. **Repository**: a git repository, committed only when the owner says (now the private GitHub
   repository `AndreyVoloshko/sre-org-toolkit`). Tests run on recorded Rally responses; live
   checks run on the owner's machine via `sre doctor`.

## Builder's calls (not discussed; easy to change)

- **Read output is redacted too**: ServiceNow per the spec, Rally text fields as well
  (`[redaction] redact_reads = true`), because that text goes to the model.
- **Mixed plans**: plan input accepts `create` and `update` lists in one file, so the daily sweep
  produces one plan and one approval. `items` is accepted as an alias of `create`.
- **Stdin drafts**: `sre plan create --file -` reads drafts from stdin, so an agent without
  file-edit tools can pass them with a heredoc.
- **`source.kind` adds `manual`** for items the user dictates directly.
- **Carryover**: `sre carryover save` stores items skipped in a sweep; `sre activity` returns them
  next time, so they are not lost.
- **PR links**: a Rally `PullRequest` connection by default; `[rally.pull_request] mode =
  "discussion"` posts the link to Discussion instead. Field names are configurable and checked by
  `doctor`.
- **Service marking**: a tag (default, optional prefix) or a custom field.
- **Required fields**: `[rally.defaults.<type>]` sets constant values for fields a workspace makes
  required (for example a defect's Severity); `doctor` lists required fields the profile misses.
- **Partial apply**: operations run in order; the first failure stops the run; the plan records
  per-operation results and cannot be applied again. Exit code 6 means "cancelled in the dialog".
- **Retries**: GET requests retry on 429/503; POST never retries, so a create cannot double.
- **Network**: only hosts from the profile; HTTPS only; `[network] ca_bundle` for a corporate CA.
- **Client setup**: when VS Code's `settings.json` contains comments, `install.py` prints the
  snippet instead of rewriting the file. Every file it changes gets a backup first.
- **Evals**: the harness, a scorer, and three synthetic cases; the 20 anonymized real threads come
  from the team.
- **Windows**: Credential Manager backend and PowerShell command rendering are written but not
  run here.

## Left open (owner fills in later)

Rally workspace and project, workflow state values, FEA/TF prefixes and key parents, the list of
business services, tags, ServiceNow instance and group, GitHub host and repositories. All of these
are profile values; none needs code.
