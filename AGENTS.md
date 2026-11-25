# Rules for agents working on this repository

This repository builds the SRE toolkit itself. To *use* it for Rally work, the installed skills apply instead.

## Hard rules

- Python 3.11+, standard library only — no third-party imports in `tools/`, `install.py`, `uninstall.py`, `tests/`, `evals/`.
- Only `sre apply` writes to Rally or anything remote. The HTTP client has GET and POST only; never add DELETE, PUT or a
  delete method to an adapter (`tests/test_no_delete.py` enforces it).
- Secrets never go into arguments, logs, plans, the audit trail, test fixtures or output. Never run `sre auth`, never read
  `~/.sre-toolkit/credentials.toml` or the keychain.
- Skills stay tracker-neutral: they call `{{SRE}} …` commands and never name Rally fields or endpoints. Rally names live in
  `tools/sre_work/adapters/rally.py` and `profiles/*.toml`.
- Templates (`skills/`, `agents/`, `hooks/`, `handoff/`) use `{{SRE}}`, `{{SRE_PS}}`, `{{SKILLS_DIR}}` — never real paths.
- A change to redaction comes with corpus lines in `tests/fixtures/redaction_corpus.json` (positives and traps).

## Working here

- Tests first; `python3 -m unittest` must pass before you are done. Use `tests/fake_rally.py`, never a real Rally.
- Exit codes: 2 validation, 3 auth, 4 API, 5 plan, 6 cancelled — raise the matching error from `sre_work.errors`.
- New CLI command: register it in `tools/sre_work/commands/`, add it to `READ_COMMANDS` in `clients.py` when it is read-only,
  and the skill contract test will check every `{{SRE}} <command>` in the markdown.
- Design and decisions: `docs/mvp-spec.md`, `docs/superpowers/specs/2026-11-25-sre-toolkit-mvp-design.md`.
