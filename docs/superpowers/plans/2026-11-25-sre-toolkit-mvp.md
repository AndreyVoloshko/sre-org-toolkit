# SRE toolkit MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A repository with a standard-library `sre` CLI over Rally WSAPI (plus read-only ServiceNow), four skills, an agent, a session hook, and an installer, so engineers track work from Copilot or Claude Code with one confirmation per write.

**Architecture:** Skills decide what to do; `tools/sre.py` validates, redacts, plans, and executes; adapters talk to Rally, ServiceNow, `gh`, and `git`. Reads go straight through. Writes go only through a signed plan that `sre apply` executes after a human approves it in the client.

**Tech Stack:** Python 3.11+ standard library only (`urllib`, `json`, `tomllib`, `hmac`, `subprocess`, `ctypes`), `unittest`, macOS `security`, `gh`, `git`.

**Spec:** `docs/mvp-spec.md` (what), `docs/superpowers/specs/2026-11-25-sre-toolkit-mvp-design.md` (approved changes and builder's calls).

## Global Constraints

- Python ≥ 3.11; no third-party imports anywhere (`tools/`, `install.py`, `uninstall.py`, `tests/`, `evals/`).
- Exit codes: 0 success, 2 validation, 3 authentication, 4 API error, 5 plan expired/changed/applied, 6 cancelled in the confirmation dialog, 1 unexpected.
- Keys never appear in arguments, logs, plans, the audit trail, or any output.
- Only `sre apply` writes to Rally. The HTTP client knows only GET and POST; the string `DELETE` does not occur in `tools/`.
- Plan TTL 15 minutes; local data retention 14 days; max operations per plan from `limits.max_items_per_plan` (10).
- Redaction label `[REDACTED:<kind>]`; kinds `token, docs, email, card, ticket, phone, name, pnr`.
- Allowlisted IDs: Rally FormattedIDs for every prefix in the profile plus `US DE TA DS TC TS F I T`, and ServiceNow `INC PRB CHG RITM REQ TASK SCTASK` numbers.
- Work item title ≤ 120 characters.
- Toolkit home `~/.sre-toolkit` (override `SRE_HOME`), directories mode 700, secret and plan files mode 600.
- Network: HTTPS only, hosts from the profile only.
- Human text by default; `--json` for agents. In JSON mode an error prints `{"error": {"code", "message", "details", "hint"}}`.
- Test command: `python3 -m unittest` from the repository root, run on Python 3.12 and 3.14.
- Commit steps are deferred: this repository is committed only when the owner asks. Each "Checkpoint" step runs the whole suite instead.

## Review Focus

1. **Profile still has placeholders** (`"<Sabre workspace>"`) when a read or write command runs → a validation error (exit 2) naming each unfilled setting, and no HTTP request. Test: Task 1 `test_require_configured_lists_placeholders`, Task 8 `test_plan_create_refuses_placeholder_profile`.
2. **Malformed drafts from an agent** (tags as a string, `done_criteria` as a string, unknown keys, wrong types, empty file, invalid JSON) → exit 2 listing every problem with its path (`create[1].tags`), never a traceback. Test: Task 5 `test_wrong_types_are_reported_per_field`, Task 8 `test_plan_create_invalid_json_exit_2`.
3. **Hostile or unusual text** (HTML tags, `&`, quotes, Polish letters, emoji, 500-character lines) → HTML-escaped in Rally fields, preview columns intact, round-trips through `to_text`. Test: Task 4 `test_to_html_escapes_markup`, Task 6 `test_preview_handles_long_and_unicode_titles`.
4. **Repeated or concurrent apply** (double approval, two sessions) → exactly one execution; the second gets exit 5. Test: Task 6 `test_lock_blocks_second_apply`, Task 8 `test_apply_twice_exit_5`.
5. **Network and TLS failures** (no route, corporate TLS interception, HTTP 401 vs 200-with-Errors) → exit 3 or 4 with a hint (`ca_bundle`, `sre auth`), never a traceback. Test: Task 4 `test_ssl_error_has_ca_hint`, Task 7 `test_rally_200_with_errors_maps_to_api_error`.

---

### Task 1: Scaffold, errors, profile and user config, CLI skeleton

**Files:**
- Create: `tools/sre.py`, `tools/sre_work/__init__.py`, `tools/sre_work/errors.py`, `tools/sre_work/config.py`, `tools/sre_work/clock.py`, `tools/sre_work/output.py`, `tools/sre_work/cli.py`, `profiles/pnr-sre.toml`
- Test: `tests/__init__.py` (puts `tools/` on `sys.path`), `tests/helpers.py`, `tests/fixtures/profile-test.toml`, `tests/test_config.py`, `tests/test_cli_basics.py`

**Interfaces:**
- Produces:
  - `errors.SreError(message, *, details: list[str] | None = None, hint: str | None = None)` with `code`, `exit_code`, `to_dict()`; subclasses `ValidationError` (2, "validation"), `AuthError` (3, "auth"), `ApiError` (4, "api"), `PlanError` (5, "plan"), `CancelledError` (6, "cancelled").
  - `config.Paths(home: Path)` with properties `config, credentials, plans, worklog, audit, state, cache` and `ensure() -> None`; `config.sre_home() -> Path`; `config.toolkit_root() -> Path`.
  - `config.Profile` (dataclass tree built from TOML): `team, tracker, language, services, tags, required_fields, rally: RallySettings, states: dict[str, StateConfig], aliases: dict[str, str], parents: list[Parent], conventions, limits: Limits, github: GithubSettings, servicenow: SnowSettings, redaction: RedactionSettings, safety: SafetySettings, path`; methods `placeholders() -> list[str]`, `require_configured(keys) -> None`, `allowed_hosts() -> set[str]`, `id_prefixes() -> list[str]`, `type_for_id(item_id) -> str`, `item_type_for(type_path) -> str`.
  - `RallySettings`: `base_url, workspace, project, project_scope_down, types: dict[str, str]` (prefix → WSAPI type path), `service_mode` (`tag|field|none`), `service_field, service_tag_prefix, done_criteria_field, pr_mode` (`connection|discussion`), `pr_fields: dict[str, str]`, `defaults: dict[str, dict]`.
  - `StateConfig(field: str, values: list[str], done: list[str])` keyed by `story|defect|task`.
  - `config.load_profile(path: Path | None = None, user: UserConfig | None = None) -> Profile`; resolution: argument → `SRE_PROFILE` → user config `profile` → the only `*.toml` in `profiles/`.
  - `config.UserConfig(profile, python, credentials_backend="auto", activity_repos=[], ca_bundle=None, apply_dialog=None)`; `load_user_config(paths) -> UserConfig`; `write_user_config(paths, values: dict) -> None`.
  - `clock.now() -> datetime` (UTC, tz-aware); tests patch it.
  - `output.Printer(stdout, stderr, json_mode)` with `emit(data, text: str)`, `error(err: SreError)`; `output.table(headers, rows, max_widths=None) -> str`.
  - `cli.main(argv: list[str] | None = None) -> int`; `cli.build_parser()`; commands so far: `version`, `profile`.

- [ ] **Step 1: Write failing tests**
  - `test_load_profile_reads_states_and_types`: test profile → `profile.states["story"].field == "ScheduleState"`, `profile.rally.types["FEA"] == "PortfolioItem/Feature"`, `profile.limits.plan_ttl_minutes == 15`.
  - `test_require_configured_lists_placeholders`: shipped `profiles/pnr-sre.toml` → `require_configured(["rally.workspace", "services"])` raises `ValidationError` whose details contain `rally.workspace` and `services`.
  - `test_profile_resolution_order`: `SRE_PROFILE` beats user config; missing file → `ValidationError`.
  - `test_type_for_id`: `"US1234" → "HierarchicalRequirement"`, `"TF12" → "PortfolioItem/TeamFeature"`, `"XX1"` → `ValidationError` with hint `sre discover`.
  - `test_paths_ensure_mode_700` (POSIX).
  - `test_cli_version_and_profile_json`: `main(["profile", "--json"])` prints JSON with `services`, `tags`, `states`, exit 0.
  - `test_cli_error_json_shape`: a command raising `ValidationError` in `--json` mode prints `{"error": {"code": "validation", ...}}`, exit 2.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_config tests.test_cli_basics -v` → FAIL (modules missing).
- [ ] **Step 3: Implement** the files above. `tools/sre.py` checks `sys.version_info >= (3, 11)` before importing anything (prints a one-line error and exits 1 otherwise), inserts its directory on `sys.path`, calls `cli.main()`. Placeholders are string values matching `^<.*>$` or lists containing one. `profiles/pnr-sre.toml` carries every setting from the design with placeholders for workspace, project, services, parents, ServiceNow instance.
- [ ] **Step 4: Run** the same command → PASS.
- [ ] **Step 5: Checkpoint** `python3 -m unittest` → all green.

### Task 2: Redaction

**Files:**
- Create: `tools/sre_work/redact.py`, `tests/fixtures/redaction_corpus.json`
- Test: `tests/test_redact.py`

**Interfaces:**
- Consumes: `Profile.id_prefixes()`, `Profile.redaction`.
- Produces: `redact.Redactor(allow: list[str], extra: list[tuple[str, str]] = ())` with `redact(text: str) -> tuple[str, Counter]`, `redact_obj(obj, skip_keys=STRUCTURAL_KEYS) -> tuple[Any, Counter]`, `find(text) -> list[tuple[str, int, int]]`; `redact.make_redactor(profile) -> Redactor`; `redact.format_summary(counts) -> str` (`"PNR×2, email×1"`, `"none"`). `STRUCTURAL_KEYS = {"_ref", "ref", "id", "type", "op", "kind", "state", "url", "target", "iteration", "service", "tags", "parent", "owner"}`.

Detection rules (applied in this order, on text with existing labels masked):
- `token`: `Bearer …`, JWT (`eyJ….….…`), Rally key `_[A-Za-z0-9]{30,}`, GitHub `gh[pousr]_…`/`github_pat_…`, AWS `AKIA[0-9A-Z]{16}`, `key|secret|password|token = value`, and strings ≥ 32 chars with Shannon entropy ≥ 4.0 that are not pure hex or a UUID.
- `docs`: an `SSR DOCS` / `DOCS` APIS element up to the end of the line.
- `email`; `card`: 13–19 digits (spaces/dashes allowed) passing Luhn, digit-bounded; `ticket`: 13 digits, optionally `ddd-dddddddddd`.
- `phone`: `+`/`00` international with 9–15 digits, `(ddd) ddd-dddd`, `ddd-ddd-dddd`, trunk-`0` numbers with separators, or digits after `phone|tel|mobile|cell`.
- `name`: GDS `SURNAME/GIVEN [TITLE]` in capitals, not preceded by a letter; without a title both parts ≥ 3 letters and neither in the tech stoplist (`HTTP, HTTPS, TCP, UDP, READ, WRITE, TRUE, FALSE, PROD, STAGE, INPUT, OUTPUT, PUSH, PULL, …`); plus `passenger|pax|traveler: Firstname Lastname`.
- `pnr`: within 40 chars after `PNR(s)`, `RLOC`, `record locator`, `locator`, `record(s)`, `booking ref/code`, `confirmation code/number`, each 6-char `[A-Z0-9]` token with at least one letter that is not allowlisted and not a stoplisted word (`UPDATE, STATUS, DELETE, INSERT, SELECT, FAILED, ACTIVE, QUEUED, CANCEL, …`).

- [ ] **Step 1: Write failing tests**
  - `test_corpus`: for every entry in `redaction_corpus.json` (≥ 50: PNRs, GDS names, phones, emails, tickets, cards, tokens, DOCS lines, and traps — ISO dates and times, IPs, versions, `US1234`, `TF12`, `INC0123456`, git SHAs, UUIDs, ports, `TCP/IP`, `CI/CD`, `HTTP/HTTPS`, `/hierarchicalrequirement/123456789012`, durations) the found kinds equal `expect` exactly; traps expect `[]`.
  - `test_redact_is_idempotent`: `redact(redact(t)[0])[1]` is empty for every corpus text.
  - `test_label_format`: `"PNR ABC12D"` → `"PNR [REDACTED:pnr]"`.
  - `test_redact_obj_skips_structural_keys`: `{"id": "US1", "title": "call +48 600 000 000"}` keeps `id`, redacts `title`, counts `{"phone": 1}`.
  - `test_profile_prefix_allowlisted`: with prefix `FEA` in the profile, `"record FEA123"` is unchanged.
  - `test_format_summary`: `{"pnr": 2, "email": 1}` → `"PNR×2, email×1"`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_redact -v` → FAIL.
- [ ] **Step 3: Implement** `redact.py` with the rules above; mask existing labels and allowlisted IDs before matching, then restore.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 3: Credential store and `sre auth`

**Files:**
- Create: `tools/sre_work/credentials.py`, `tools/sre_work/commands/__init__.py`, `tools/sre_work/commands/auth.py`
- Modify: `tools/sre_work/cli.py` (register `auth`)
- Test: `tests/test_credentials.py`, `tests/test_cli_auth.py`

**Interfaces:**
- Consumes: `Paths`, `UserConfig.credentials_backend`.
- Produces:
  - `KNOWN_KEYS: dict[str, str]` (`rally.ro`, `rally.rw`, `snow.user`, `snow.password`, `snow.apikey`, `toolkit.plan_key` → description); `ENV_VARS` (`SRE_RALLY_KEY_RO`, `SRE_RALLY_KEY_RW`, `SRE_SNOW_USER`, `SRE_SNOW_PASSWORD`, `SRE_SNOW_API_KEY`, `SRE_PLAN_KEY`).
  - Backends with `name`, `available() -> bool`, `get(key) -> str | None`, `set(key, value) -> None`, `delete(key) -> bool`: `KeychainBackend(service="sre-toolkit", keychain: str | None = None, runner=subprocess.run)`, `WinCredBackend()`, `SecretServiceBackend(runner)`, `FileBackend(path)`.
  - `make_backend(name: str, paths: Paths, runner=subprocess.run) -> Backend` (`auto`: Keychain on macOS, Credential Manager on Windows, Secret Service if `secret-tool` exists, else file; `SRE_CREDENTIALS_BACKEND` overrides).
  - `CredentialStore(backend, environ=os.environ)`: `get(key)`, `require(key, purpose) -> str` (raises `AuthError` with hint `run: sre auth`), `source(key) -> str | None`, `set(key, value)`, `delete(key) -> bool`, `plan_key() -> bytes` (get-or-create 32 random bytes, hex).
  - CLI: `sre auth` (wizard for `rally.ro`, `rally.rw`, plus ServiceNow keys when enabled), `sre auth set KEY [--stdin]`, `sre auth status [--check]`, `sre auth delete KEY`. `check` callback: `validate_rally_key(profile, key, http) -> User` (Task 7 provides it; until then the wizard stores without validation behind a seam `commands.auth.VALIDATORS`).

- [ ] **Step 1: Write failing tests**
  - `test_env_beats_backend`: env `SRE_RALLY_KEY_RO=x` and backend value `y` → `get` is `x`, `source` is `"env"`.
  - `test_file_backend_roundtrip_and_mode`: set/get/delete; file mode `0o600`; value with quotes and backslashes survives.
  - `test_keychain_backend_commands`: a fake runner records argv; `set` sends the secret on stdin as `-X <hex>` to `security -i`, never in argv; `get` calls `find-generic-password -s sre-toolkit -a rally.ro -w`; exit 44 → `None`.
  - `test_keychain_real_temp_keychain` (macOS only, skipped elsewhere): creates a temp keychain in a temp dir, roundtrips a value, deletes the keychain.
  - `test_secret_service_backend_commands`: `secret-tool store` gets the secret on stdin.
  - `test_require_missing_raises_auth_error_with_hint`.
  - `test_plan_key_created_once`: two calls return the same 32 bytes.
  - `test_auth_set_refuses_without_tty`: `main(["auth", "set", "rally.ro"])` with non-tty stdin → exit 2, message mentions running it in your own terminal.
  - `test_auth_set_stdin_stores_without_echo`: `--stdin` with `"_abc\n"` stores `_abc`; output never contains the value.
  - `test_auth_status_json_never_prints_values`: JSON lists keys with `set` and `source` only.
  - `test_unknown_key_rejected`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_credentials tests.test_cli_auth -v` → FAIL.
- [ ] **Step 3: Implement.** Keychain `set` runs `security -i` with stdin `add-generic-password -U -s <svc> -a <key> -l "SRE toolkit <key>" -X <hex> [keychain]\n`. `WinCredBackend` uses `advapi32.CredWriteW/CredReadW/CredDeleteW/CredFree`, target `sre-toolkit:<key>`, UTF-8 blob, `CRED_PERSIST_LOCAL_MACHINE`. `FileBackend` writes `[credentials]` TOML with escaped basic strings, `os.open(..., 0o600)`. Interactive input via `getpass.getpass`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 4: HTTP client and rich text

**Files:**
- Create: `tools/sre_work/http.py`, `tools/sre_work/richtext.py`
- Test: `tests/test_http.py`, `tests/test_richtext.py`

**Interfaces:**
- Produces:
  - `http.Request(method, url, headers, body: bytes | None, timeout: float)`, `http.Response(status, headers, body)` with `json()`.
  - `http.HttpClient(allowed_hosts: set[str], *, transport=None, timeout=30.0, ca_bundle=None, retries=2, sleep=time.sleep)`: `get_json(url, params=None, headers=None)`, `post_json(url, body, params=None, headers=None)`.
  - `http.HttpError(ApiError)` with `status`, `payload`; 401/403 raise `AuthError`.
  - `http.set_default_transport(transport | None)` (test seam used by CLI tests).
  - `richtext.to_html(text: str) -> str`, `richtext.html_list(items: list[str]) -> str`, `richtext.to_text(html: str) -> str`.

- [ ] **Step 1: Write failing tests**
  - `test_rejects_host_not_in_allowlist`, `test_rejects_http_scheme`, `test_only_get_and_post_exist` (`not hasattr(HttpClient, "delete")`, `HttpClient.request` is private and asserts method in `{"GET", "POST"}`).
  - `test_get_retries_on_503_then_succeeds` (fake transport + fake sleep), `test_post_never_retries`.
  - `test_401_raises_auth_error`, `test_500_raises_api_error_with_body_message`.
  - `test_ssl_error_has_ca_hint`: transport raising `ssl.SSLCertVerificationError` → `ApiError` whose hint mentions `ca_bundle`.
  - `test_url_error_is_api_error_with_host` (network down).
  - `test_to_html_escapes_markup`: `"<script>& \"x\""` → contains `&lt;script&gt;&amp;`, no `<script>`.
  - `test_to_html_lists_and_paragraphs`: `"a\n\n- b\n- c"` → `<p>a</p><ul><li>b</li><li>c</li></ul>`.
  - `test_to_text_roundtrip_unicode`: `to_text(to_html("Zażółć 🚀\n- x"))` contains `Zażółć 🚀` and `- x`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_http tests.test_richtext -v` → FAIL.
- [ ] **Step 3: Implement.** Default transport uses `urllib.request` with an `ssl` context (`cafile=ca_bundle`). Retries only for GET on 429/502/503/504, honouring `Retry-After` up to 10 s.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 5: Work item model and draft validation

**Files:**
- Create: `tools/sre_work/model.py`
- Test: `tests/test_model.py`

**Interfaces:**
- Consumes: `Profile`.
- Produces:
  - Constants `ITEM_TYPES = ("story", "defect", "task")`, `SOURCE_KINDS = ("thread", "email", "incident", "session", "pr", "manual")`, `ITERATIONS = ("current", "next", "none")`, `MAX_TITLE = 120`.
  - Dataclasses: `Source(kind, ref, note="")`; `Draft(type, title, context, done_criteria, service, source, owner=None, parent=None, iteration="current", estimate=None, tags=[])`; `Change(state=None, block_reason=None, unblock=False, comment=None, pr_url=None, pr_title=None)` with `is_empty()`; `PlanInput(creates: list[Draft], updates: list[tuple[str, Change]])`; `User(ref, username, display_name, email)`; `WorkItem(id, type, title, state, blocked=False, blocked_reason="", owner="", iteration="", url="", ref="", tags=[], estimate=None, parent="", description="", children=[], discussion=[], updated="")` with `to_dict()`; `Iteration(ref, name, start, end, items=[])`.
  - `parse_plan_input(data: Any, profile) -> PlanInput` (keys `create` or `items`, and `update` entries `{"id", "state", "block", "unblock", "comment", "pr_url", "pr_title"}`); `parse_change(item_id, fields, profile) -> Change`; `normalize_state(value, item_type, profile) -> str`; `slugify(title, max_len=40) -> str`; `branch_name(item_id, title, convention="{id}-{slug}") -> str`.

- [ ] **Step 1: Write failing tests**
  - `test_valid_story_parses` (spec example JSON from `mvp-spec.md` with the test profile's service).
  - `test_wrong_types_are_reported_per_field`: `tags: "toil"`, `done_criteria: "x"`, `estimate: "big"`, unknown key `colour` → one `ValidationError` whose details include `create[0].tags`, `create[0].done_criteria`, `create[0].estimate`, `create[0].colour`.
  - `test_task_requires_parent`, `test_story_requires_done_criteria`, `test_title_over_120_rejected`, `test_unknown_service_and_tag_rejected` (message lists allowed values), `test_iteration_values`, `test_source_kind_values`.
  - `test_too_many_items`: 11 drafts with limit 10 → `ValidationError`.
  - `test_normalize_state_aliases`: `"done"` → `"Completed"`; `"Accepted"` for a task → `ValidationError` listing task states.
  - `test_block_requires_reason`: update `{"id": "US1", "block": ""}` → `ValidationError`.
  - `test_empty_change_rejected`.
  - `test_branch_name`: `("US1234", "Alert on PNR sync queue lag above 5 min")` → `"US1234-alert-on-pnr-sync-queue-lag-above-5-min"` cut at 40 slug chars on a word boundary.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_model -v` → FAIL.
- [ ] **Step 3: Implement** `model.py`; required fields also come from `profile.required_fields`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 6: Plans, signing, audit, confirmation dialog

**Files:**
- Create: `tools/sre_work/plans.py`, `tools/sre_work/audit.py`, `tools/sre_work/confirm.py`
- Test: `tests/test_plans.py`, `tests/test_confirm.py`

**Interfaces:**
- Consumes: `Paths`, `CredentialStore.plan_key`, `Redactor`, `clock.now`.
- Produces:
  - `plans.Plan` dataclass: `id, created_at, expires_at, author: dict, tracker, scope: dict, operations: list[dict], duplicates: list[dict], warnings: list[str], redactions: dict[str, int], ops_sha256="", mac="", status="pending", results: list[dict] = [], applied_at=None`.
  - `plans.PlanStore(paths, key_provider: Callable[[], bytes], clock=clock.now)`: `new_id() -> str` (`p-` + 6 hex), `create(**fields) -> Plan` (sets times from TTL, signs, saves), `load(plan_id) -> Plan`, `verify(plan, *, user_ref, redactor, max_ops) -> None`, `lock(plan_id)` (context manager), `mark(plan, status, results) -> None`, `cleanup(retention_days) -> int`.
  - MAC = HMAC-SHA256(key, canonical JSON of `id, created_at, expires_at, author, tracker, scope, operations`); `ops_sha256` = SHA-256 of canonical operations.
  - Statuses: `pending`, `applying`, `applied`, `partial`, `failed`.
  - `plans.render_preview(plan, now) -> str` — first line `Plan p-7f3a1c · 2 operations · expires in 15 min · redactions: PNR×2, email×1`, a table `# OP TARGET TITLE / CHANGE SERVICE TAGS`, a details block per create (type, parent, owner, iteration, estimate, source, done criteria, context), duplicates lines, last line `Apply: sre apply p-7f3a1c`.
  - `audit.record(paths, *, event, user, plan_id=None, op=None, target=None, item_id=None, fields=(), plan_sha256=None, result="ok", error=None) -> None` (JSON line; no field text).
  - `confirm.confirm_apply(plan, *, enabled: bool, runner=subprocess.run, platform=sys.platform) -> None` (no-op when disabled; macOS `osascript` with text passed via `argv`, buttons Cancel/Apply, default Cancel, gives up after 120 s → `CancelledError`; other platforms → `SreError` "dialog not available").

- [ ] **Step 1: Write failing tests**
  - `test_create_and_load_roundtrip_mode_600`.
  - `test_expired_plan_rejected` (patch clock +16 min → `PlanError`, message contains `expired`).
  - `test_tampered_operations_rejected`: edit the JSON on disk (change a title) and recompute `ops_sha256` → `PlanError` "changed after preview" (MAC fails).
  - `test_wrong_user_rejected` → `AuthError`.
  - `test_second_pass_redaction_finds_pii_rejected`: plant `john@x.com` in an operation and re-sign with the key → `PlanError`.
  - `test_too_many_ops_rejected` → `ValidationError`.
  - `test_lock_blocks_second_apply`: nested `lock(id)` → `PlanError`.
  - `test_applied_plan_cannot_be_verified_again` (status `applied` and `partial` → `PlanError`).
  - `test_cleanup_removes_old_plans`.
  - `test_preview_handles_long_and_unicode_titles`: 120-char Polish title → every table line ≤ 120 chars; details contain the full title.
  - `test_audit_has_no_field_text`: record with `fields=["Name"]` → line contains `"Name"` and no title text.
  - `test_confirm_disabled_is_noop`, `test_confirm_macos_cancel_raises` (fake runner returns exit 1), `test_confirm_macos_apply_passes` (stdout `button returned:Apply`), `test_confirm_text_passed_as_argv_not_script`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_plans tests.test_confirm -v` → FAIL.
- [ ] **Step 3: Implement.** The lock is `plans/<id>.lock` opened with `O_CREAT | O_EXCL`, removed on exit. `verify` checks in order: status, expiry, MAC, `ops_sha256`, author, count, second redaction pass.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 7: Rally adapter — reads, discovery, fake Rally

**Files:**
- Create: `tools/sre_work/adapters/__init__.py`, `tools/sre_work/adapters/base.py`, `tools/sre_work/adapters/rally.py`, `tools/sre_work/cache.py`, `tools/sre_work/commands/reads.py`
- Modify: `tools/sre_work/cli.py` (`whoami`, `search`, `get`, `mine`, `iteration`, `discover`), `tools/sre_work/commands/auth.py` (real Rally validator)
- Test: `tests/fake_rally.py`, `tests/fixtures/rally/*.json`, `tests/test_rally_reads.py`, `tests/test_cli_reads.py`

**Interfaces:**
- Consumes: `Profile`, `CredentialStore`, `HttpClient`, `richtext.to_text`, `Redactor`, model dataclasses.
- Produces:
  - `base.Tracker` protocol: `name`, `whoami() -> User`, `search(q: SearchQuery) -> list[WorkItem]`, `get(item_id) -> WorkItem`, `my_items(state=None, iteration=None) -> list[WorkItem]`, `iteration(which="current") -> Iteration`, `plan_create(draft) -> dict`, `plan_update(item_id, change) -> dict`, `apply(op: dict) -> dict`; no delete. `base.SearchQuery(text=None, service=None, state=None, type=None, limit=20, include_done=False)`.
  - `rally.q_and(*clauses) -> str`, `rally.q_or(*clauses) -> str` (binary nesting `((A) AND (B))`), `rally.q_eq(field, value)`, `rally.q_contains(field, value)` (values stripped of `"` and `\`).
  - `rally.RallyTracker(profile, creds, http, cache=None)`: the reads above plus `discover() -> dict` (`types: [{prefix, type_path, name, ordinal}]`, `states: {type_path: {field: [values]}}`, `tags: [names]`, `portfolio: [{id, name, type_path, state}]`, `workspace`, `project`), `attributes(type_path) -> dict[str, dict]` (`{"type", "required", "allowed"}`), `ui_url(type_path, oid) -> str`, `workspace_ref()`, `project_ref()`.
  - `cache.Cache(path, clock)`: `get(key, ttl_s)`, `put(key, value)`.
  - `adapters.make_tracker(profile, creds, http) -> Tracker`.
  - `commands.auth.validate_rally_key(profile, key, http) -> User`.
  - `tests/fake_rally.FakeRally`: an in-memory WSAPI that serves fixtures and supports query by `FormattedID`, `Owner`, `Iteration`, `Name contains`, create, update, `conversationpost/create`, `pullrequest/create`, `user`, `workspace`, `project`, `tag`, `iteration`, `typedefinition`; records every request (`requests: list[Request]`).

- [ ] **Step 1: Write failing tests**
  - `test_q_and_nests_binary`: `q_and("(A = 1)", "(B = 2)", "(C = 3)")` → `"(((A = 1) AND (B = 2)) AND (C = 3))"`.
  - `test_whoami_uses_ro_key_header`: request carries `ZSESSIONID` equal to the RO key and the `X-RallyIntegrationName: sre-toolkit` header.
  - `test_workspace_and_project_resolved_and_cached`: second call makes no request.
  - `test_search_builds_query_and_scopes_project`: `text="pnr sync"`, `service="PNR Sync"` (tag mode) → query contains `(Name contains "pnr")`, `(Name contains "sync")`, `(Tags.Name = "PNR Sync")`, and every done state excluded; params include `project=/project/<oid>`, `projectScopeDown=false`, `fetch=` with an explicit field list.
  - `test_get_returns_children_and_latest_comments`: `US1234` → tasks listed, 3 newest comments, description converted to text and redacted.
  - `test_my_items_filters_owner_and_iteration`: query contains `(Owner = /user/<oid>)` and `(Iteration = /iteration/<oid>)`.
  - `test_iteration_current_lists_blockers`.
  - `test_pagination_follows_total_result_count` (250 results, pagesize 200 → two requests).
  - `test_rally_200_with_errors_maps_to_api_error`; `test_not_authorized_maps_to_auth_error`.
  - `test_discover_lists_prefixes_states_tags_portfolio`.
  - `test_cli_mine_json` and `test_cli_get_text` through `cli.main` with `FakeRally` installed via `http.set_default_transport`.
  - `test_read_refuses_placeholder_profile`: shipped profile → exit 2, `FakeRally.requests` empty.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_rally_reads tests.test_cli_reads -v` → FAIL.
- [ ] **Step 3: Implement.** Endpoint = lowercased type path; GET with `workspace`, `project`, `projectScopeDown`, `projectScopeUp=false`, `fetch`, `query`, `order`, `start`, `pagesize=200`. Workspace by name: `/workspace?query=(Name = "...")`, falling back to `/subscription` → `Workspaces`. Tags from `_tagsNameArray` when present. UI URL `https://<host>/#/detail/<userstory|defect|task|portfolioitem/x>/<oid>`. Cache workspace, project, user (24 h) and iteration (1 h) in `~/.sre-toolkit/cache.json`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 8: Rally planning, apply, and the plan/apply commands

**Files:**
- Modify: `tools/sre_work/adapters/rally.py`, `tools/sre_work/cli.py`
- Create: `tools/sre_work/commands/plan.py`
- Test: `tests/test_rally_writes.py`, `tests/test_cli_plan_apply.py`

**Interfaces:**
- Consumes: Tasks 5–7.
- Produces:
  - `RallyTracker.plan_create(draft) -> dict` → `{"op": "create", "item": <draft dict>, "resolved": {"type_path", "project", "owner_ref", "owner_name", "parent_ref", "parent_field", "parent_name", "iteration_ref", "iteration_name", "tag_refs", "service_value"}, "duplicates": [{"id", "title", "state", "score"}], "warnings": [...]}`; validation failures raise `ValidationError`.
  - `RallyTracker.plan_update(item_id, change) -> dict` → `{"op": "update", "target": id, "target_ref", "type_path", "title", "owner", "not_mine": bool, "before": {"state", "blocked"}, "change": <change dict with normalized state>, "field": <state field>}`.
  - `RallyTracker.apply(op) -> dict` → `{"id", "url", "ref", "actions": [{"action": "create|update|comment|link_pr", "ok": bool, "error"?}]}`; uses the RW key; dispatches to `create`, `update`, `comment`, `link_pr`.
  - `RallyTracker.find_duplicates(draft) -> list[dict]` (terms = 3 longest non-stopword title words; OR query on `Name contains` plus `Description contains "<source.ref>"` for incidents; score = Jaccard of title tokens; keep ≥ 0.4, top 3).
  - `commands.plan.run_plan_create(ctx, file) -> int`, `run_plan_update(ctx, args) -> int`, `run_plan_show(ctx, plan_id) -> int`, `run_apply(ctx, plan_id) -> int`.

- [ ] **Step 1: Write failing tests**
  - `test_create_body_story`: exact POST body to `/hierarchicalrequirement/create` — `Name`, `Description` (HTML with context, "Done when" list, source line, marker `sre-toolkit`), `Project {_ref}`, `Owner {_ref}` (me), `Iteration {_ref}`, `Tags [{_ref}…]` including the service tag, `PortfolioItem {_ref}` for a `TF` parent.
  - `test_create_task_uses_workproduct_and_estimate`; `test_defect_parent_is_requirement`; `test_defect_with_portfolio_parent_rejected`.
  - `test_missing_tag_in_rally_is_validation_error` (never creates tags).
  - `test_done_criteria_field_mode`: with `done_criteria_field = "c_AcceptanceCriteria"` the list goes there, not into Description.
  - `test_defaults_applied`: `[rally.defaults.defect] Severity = "Minor Problem"` appears in the defect body.
  - `test_update_state_and_block`: `ScheduleState` for a story, `State` for a task, `Blocked`/`BlockedReason`; unblock sends `Blocked: false, BlockedReason: ""`.
  - `test_comment_posts_conversationpost`: body `{"ConversationPost": {"Artifact": {"_ref"}, "Text": "<p>…</p>"}}`.
  - `test_link_pr_connection_and_discussion_modes`.
  - `test_duplicates_scored`.
  - `test_apply_stops_at_first_failure_marks_partial`.
  - CLI (S1, S3): `test_plan_create_preview_then_apply` (stdin drafts → preview text with plan id and `redactions: PNR×1` → `apply` → IDs, URLs, branch suggestion; audit has one `create` line); `test_plan_create_invalid_json_exit_2`; `test_plan_create_refuses_placeholder_profile`; `test_apply_twice_exit_5`; `test_apply_expired_exit_5`; `test_apply_tampered_exit_5`; `test_plan_update_other_owner_flagged_not_mine`; `test_mixed_plan_create_and_update`; `test_apply_dialog_cancel_exit_6` (dialog enabled, fake runner cancels, no POST recorded).
- [ ] **Step 2: Run** `python3 -m unittest tests.test_rally_writes tests.test_cli_plan_apply -v` → FAIL.
- [ ] **Step 3: Implement.** `plan create`: parse input → `require_configured` → redact drafts (summary kept) → `tracker.plan_create` per draft → `tracker.plan_update` per update → `PlanStore.create` → print preview. `apply`: load → lock → verify (user from `whoami` with the RW key) → `confirm_apply` → mark `applying` → `tracker.apply` per op with audit → mark `applied` / `partial` / `failed` → print results.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 9: ServiceNow adapter and `sre snow`

**Files:**
- Create: `tools/sre_work/adapters/servicenow.py`, `tools/sre_work/commands/snow.py`
- Modify: `tools/sre_work/cli.py`
- Test: `tests/test_servicenow.py`

**Interfaces:**
- Produces: `servicenow.ServiceNow(profile, creds, http)`: `get(number) -> dict`, `mine(since: datetime) -> list[dict]`, `ping() -> None`. Tables by prefix: `INC → incident`, `PRB → problem`, `CHG → change_request`. Fields `number, short_description, description, priority, state, cmdb_ci, assignment_group, assigned_to, opened_at, resolved_at, close_notes, sys_id`. Output dict adds `url` = `<instance>/<table>.do?sys_id=<id>`. All text redacted.

- [ ] **Step 1: Write failing tests**
  - `test_get_builds_query_and_basic_auth`: GET `/api/now/table/incident` with `sysparm_query=number=INC0123456`, `sysparm_display_value=true`, `sysparm_exclude_reference_link=true`, `sysparm_limit=1`, `Authorization: Basic …`.
  - `test_apikey_mode_header`: `x-sn-apikey`.
  - `test_mine_filters_group_and_date`: `assignment_group.name=PNR SRE^sys_updated_on>=2026-11-24 00:00:00^ORDERBYDESCsys_updated_on`.
  - `test_output_redacted`.
  - `test_disabled_profile_raises_validation`: `sre snow get` with `servicenow.enabled = false` → exit 2, hint to paste the incident text.
  - `test_unknown_prefix_rejected`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_servicenow -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 10: Activity, worklog, carryover

**Files:**
- Create: `tools/sre_work/activity.py`, `tools/sre_work/worklog.py`, `tools/sre_work/state.py`, `tools/sre_work/commands/activity.py`
- Modify: `tools/sre_work/cli.py` (`activity`, `worklog add|show`, `carryover show|save`, `redact`)
- Test: `tests/test_activity.py`, `tests/test_worklog.py`

**Interfaces:**
- Produces:
  - `activity.parse_since(value, now, last_sweep=None) -> datetime`: `today`, `yesterday` (previous working day: Monday → Friday), `Nd`, `last-sweep`, `YYYY-MM-DD`.
  - `activity.collect(paths, profile, user_cfg, since, *, runner=subprocess.run, cwd=None) -> dict` → `{"since", "commits", "prs", "sessions", "carryover", "warnings"}`; commits from `user_cfg.activity_repos` + session cwds + `cwd`; PRs from `gh search prs --author @me --updated ">=<date>" --json number,title,url,state,repository,updatedAt` (`GH_HOST` from profile, `--owner` from profile org); every text redacted; `ids` extracted per commit/PR/session.
  - `activity.extract_ids(text, prefixes) -> list[str]`.
  - `worklog.add_entry(paths, payload: dict, source: str, *, runner=subprocess.run) -> dict` (fields `ts, source, session, cwd, repo, branch, head, diff_stat, ids, reason`; accepts Claude `session_id`/`cwd`/`reason` and Copilot `sessionId`/`cwd`/`reason`/`timestamp`); `worklog.read_entries(paths, since) -> list[dict]`; `worklog.cleanup(paths, retention_days) -> int`.
  - `state.load(paths) -> dict`, `state.save_carryover(paths, items: list[dict]) -> None` (sets `last_sweep`), `state.carryover(paths) -> list[dict]`, `state.last_sweep(paths) -> datetime | None`.
  - CLI `worklog add` always exits 0 (errors to stderr) and never reads stdin from a TTY.

- [ ] **Step 1: Write failing tests**
  - `test_parse_since_previous_working_day`: Monday 2026-11-23 → Friday 2026-11-20 00:00 local.
  - `test_git_commits_in_temp_repo`: a real temp repo with two commits by the configured email → both found, `ids` from `US1234-fix` branch/subject.
  - `test_gh_missing_is_warning_not_error`.
  - `test_worklog_add_claude_payload` and `test_worklog_add_copilot_payload` (temp repo; branch and diff stat recorded; nothing but metadata stored).
  - `test_worklog_add_outside_git_repo_ok`.
  - `test_carryover_save_and_show` (JSON stdin; `last_sweep` set; `activity --since last-sweep` uses it).
  - `test_activity_text_redacted` (commit subject with a phone number).
  - `test_cli_redact_stdin`: `"PNR ABC12D"` → stdout `PNR [REDACTED:pnr]`, stderr summary.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_activity tests.test_worklog -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 11: `sre doctor`

**Files:**
- Create: `tools/sre_work/doctor.py`
- Modify: `tools/sre_work/cli.py`
- Test: `tests/test_doctor.py`

**Interfaces:**
- Produces: `doctor.Check(name, status, detail, hint="")` (`status` in `ok|warn|fail|skip`); `doctor.run(ctx, *, offline=False) -> list[Check]`; CLI prints a table (✓ ! ✗ –) and exits 0 when nothing failed, else the exit code of the first failure class (2 config, 3 auth, 4 API).
- Checks: Python version; home and file permissions; profile loads, placeholders left; credential backend; `rally.ro` and `rally.rw` present; RO key valid (whoami); RW key same user; workspace and project resolve (OIDs shown); profile prefixes vs workspace types; state values vs allowed values; tags exist; service field/tags; done-criteria field; PullRequest and ConversationPost field names; required fields the profile does not cover; parents exist and are lowest-level portfolio items or stories; current iteration; `git`; `gh` installed and signed in; ServiceNow reachable when enabled; skills, agent, hooks, approval rules installed (reads the install manifest).

- [ ] **Step 1: Write failing tests**
  - `test_doctor_all_ok_with_fake_rally`.
  - `test_doctor_reports_placeholders_offline` (shipped profile, `--offline`) → `fail` for profile with each placeholder listed.
  - `test_doctor_state_mismatch_warns` (profile has `Accepted`, Rally does not).
  - `test_doctor_missing_tag_fails` with hint "create the tag in Rally".
  - `test_doctor_rw_key_other_user_warns`.
  - `test_doctor_credentials_file_mode_warns` (file backend, mode 644).
  - `test_doctor_exit_code_auth` (invalid RO key → exit 3).
- [ ] **Step 2: Run** `python3 -m unittest tests.test_doctor -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 12: Skills, agent, hook templates, handoff prompt

**Files:**
- Create: `skills/sre-capture-work/SKILL.md`, `skills/sre-capture-work/references/work-item.md`, `skills/sre-capture-work/references/examples.md`, `skills/sre-log-progress/SKILL.md`, `skills/sre-my-work/SKILL.md`, `skills/sre-daily-sweep/SKILL.md`, `skills/_shared/rules.md` (copied into each skill's `references/` by install), `agents/work-tracker.md`, `hooks/copilot-cli.json`, `hooks/claude-code.json`, `handoff/m365-copilot.md`
- Test: `tests/test_skills.py`

**Interfaces:**
- Consumes: CLI command names from Tasks 1–11.
- Produces: templates using placeholders `{{SRE}}` (the full command, e.g. `/usr/local/bin/python3.12 /path/tools/sre.py`) and `{{TOOLKIT_ROOT}}`; install renders them.

- [ ] **Step 1: Write failing tests**
  - `test_skill_frontmatter`: every `skills/*/SKILL.md` starts with `---`, has `name` equal to its folder and a `description` ≤ 1024 chars.
  - `test_skill_commands_exist`: every `{{SRE}} <command> [<sub>]` in skills, agent, and hooks parses with `cli.build_parser()`.
  - `test_skills_never_hardcode_paths`: no `/Users/`, `~/.sre-toolkit/credentials`, or `python3 tools/sre.py` in templates.
  - `test_apply_rule_in_every_write_skill`: capture, log-progress, and daily-sweep mention `apply` only together with the explicit-yes rule text from `_shared/rules.md`.
  - `test_handoff_block_fields`: `handoff/m365-copilot.md` contains `sre-items:` and the fields `title, type, service, context, done, owner, source`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_skills -v` → FAIL.
- [ ] **Step 3: Write** the markdown. Shared rules: show the preview verbatim in a code block; never call `apply` without an explicit "yes" for that plan id; on errors show the CLI message; write items in the profile language, reply in the user's; never run `sre auth` or read credential files — tell the user to run `sre auth` in their own terminal.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 13: `install.py` and `uninstall.py`

**Files:**
- Create: `install.py`, `uninstall.py`, `tools/sre_work/clients.py` (shared settings-merge helpers)
- Test: `tests/test_install.py`

**Interfaces:**
- Consumes: Task 12 templates, `config.write_user_config`.
- Produces:
  - `clients.sre_command(python: str, sre_py: Path, windows: bool) -> str`.
  - `clients.render(text, sre_cmd, root) -> str`.
  - `clients.merge_claude_settings(path, sre_cmd, backup=True) -> list[str]` (adds `permissions.ask` = apply, `permissions.allow` = read commands and `plan`, `permissions.deny` = `auth`, `Read(~/.sre-toolkit/credentials.toml)`, `Edit(~/.sre-toolkit/**)`, `Bash(security find-generic-password *)`; adds `hooks.SessionEnd` entry; keeps every existing key; idempotent).
  - `clients.unmerge_claude_settings(path) -> list[str]`.
  - `clients.merge_vscode_settings(path) -> tuple[bool, str]` (adds `chat.tools.terminal.autoApprove` keys: apply and auth → `false`, read commands → `true`; refuses to write when the file is not strict JSON and returns the snippet).
  - `install.main(argv) -> int` with `--dry-run`, `--no-claude`, `--no-copilot`, `--no-vscode`; writes `~/.sre-toolkit/install-manifest.json`. `uninstall.main(argv) -> int` with `--purge`.
  - Targets: `~/.copilot/skills/<name>/`, `~/.claude/skills/<name>/` (each with a `.sre-toolkit` marker), `~/.copilot/agents/work-tracker.agent.md` (`tools: ["execute", "read", "search"]`), `~/.claude/agents/work-tracker.md` (`tools: Bash, Read, Grep, Glob`), `~/.copilot/hooks/sre-worklog.json`, Claude `SessionEnd` hook, VS Code user `settings.json` (macOS `~/Library/Application Support/Code/User/`, Linux `~/.config/Code/User/`, Windows `%APPDATA%\Code\User\`). `COPILOT_HOME` and `CLAUDE_CONFIG_DIR` respected.

- [ ] **Step 1: Write failing tests** (all with `HOME` pointed at a temp dir)
  - `test_install_creates_skills_agents_hooks_and_manifest`: rendered skills contain the absolute interpreter path and no `{{`.
  - `test_install_preserves_existing_claude_settings_and_backs_up`: pre-existing `{"model": "x", "permissions": {"allow": ["Bash(ls *)"]}}` keeps both; a backup file exists.
  - `test_install_is_idempotent` (second run adds no duplicates).
  - `test_vscode_jsonc_not_rewritten`: a settings file with `//` comments is byte-identical after install; output contains the snippet.
  - `test_existing_foreign_skill_dir_backed_up`.
  - `test_uninstall_removes_only_ours`.
  - `test_install_dry_run_writes_nothing`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_install -v` → FAIL.
- [ ] **Step 3: Implement.** Interpreter = `sys._base_executable` when in a venv, else `sys.executable`; refuse to install below 3.11.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** full suite.

### Task 14: Evals harness, docs, end-to-end verification

**Files:**
- Create: `evals/capture/README.md`, `evals/capture/cases/001-sync-lag-thread.json`, `002-incident-followup.json`, `003-toil-request-email.json`, `evals/score.py`, `README.md`, `AGENTS.md`, `CLAUDE.md`, `.gitignore`
- Test: `tests/test_evals.py`, `tests/test_no_delete.py`

**Interfaces:**
- Produces: `evals/score.py --cases DIR --results DIR [--json]` → per case and field: `type` exact, `service` exact, `tags` set equal, `title` token overlap ≥ 0.5 with expected keywords, `done_criteria` non-empty, `source.kind` exact, item count exact; a case passes when every field passes; exit 0 when passed ≥ `--min` (default 15 of 20, scaled to the number of cases).

- [ ] **Step 1: Write failing tests**
  - `test_score_perfect_and_failing_case`.
  - `test_no_delete_anywhere`: no `DELETE` token in `tools/**/*.py`; no adapter class has a method named `delete`; `HttpClient` refuses `"DELETE"`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_evals tests.test_no_delete -v` → FAIL.
- [ ] **Step 3: Implement** the scorer and cases; write `README.md` (what it is, 15-minute start: keys → `sre auth` → `install.py` → `sre discover` → fill the profile → `sre doctor`; scenarios with phrases; troubleshooting; security FAQ), `AGENTS.md` (rules for agents working on the toolkit), `CLAUDE.md` (`@AGENTS.md`), `.gitignore`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Verify end to end**
  - `python3.12 -m unittest` and `python3.14 -m unittest` → all green.
  - Smoke run against `FakeRally` through the real CLI: S1 (thread → plan → apply), S3 (update), S4 (`mine`, `iteration`, `activity`), S5 (mixed plan + carryover).
  - `HOME=<tmp> python3 install.py` then `HOME=<tmp> <rendered command> doctor --offline` → runs, lists placeholders.
  - `python3 tools/sre.py auth status` on this Mac → Keychain backend detected, nothing printed but presence.
