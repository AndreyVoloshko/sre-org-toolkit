---
name: sre-capture-work
description: Use when the user wants new Rally work items — "create a ticket", "track this", "make a story/defect/task for this" — or pastes a Teams thread, an email, an `sre-items:` block from M365 Copilot, or gives a ServiceNow number (INC…, PRB…, CHG…) whose follow-up work should be tracked.
---

# Capture work into Rally

You extract and phrase; the CLI validates, redacts, finds duplicates and writes. Read `references/rules.md` before the first write. Field rules: `references/plan-input.md`. Worked examples: `references/examples.md`.

## Steps

1. **Profile.** Once per conversation: `{{SRE}} profile --json` — services, tags, parents, language.
2. **Input.**
   - Pasted thread or email: work from the text.
   - `sre-items:` block: map `done` → `done_criteria`; `source: "teams: …"` → `{"kind": "thread", "ref": "…"}`, `"email: …"` → kind `email`.
   - INC/PRB/CHG number: `{{SRE}} snow get <number> --json`. If ServiceNow is not enabled, ask the user to paste the incident text.
   - "this session": the conversation, `git branch --show-current` and `git status` → `source.kind = "session"`.
3. **Extract 1–10 drafts.** One draft = one outcome. The title states the outcome, not the activity ("Alert on PNR sync queue lag above 5 min", not "Look into alerting"). Manual ops and interrupts get tag `toil`; incident follow-ups get tag `incident-followup` and `source: {"kind": "incident", "ref": "INC…"}`. The service must be one of the profile services — ask if it is unclear rather than guessing.
4. **Existing items.** Per draft: `{{SRE}} search --text "<2–3 key words>" --service "<service>" --json`. If an open item already covers the outcome, propose an update to it instead (comment, state) and leave the draft out.
5. **Plan.** `{{SRE}} plan create --file -` with the drafts on stdin (`references/plan-input.md`). A validation error lists every problem; fix the drafts and run it again.
6. **Preview.** Reply with the CLI output in a code block, unchanged, then "Create these in Rally? (plan p-xxxxxx)". Point out any `Duplicates:` line.
7. **Apply** only after an explicit yes for that plan id: `{{SRE}} apply <plan-id>`.
8. **Report** IDs and links from the apply output and the suggested branch names.

## Changes before apply

"Drop #2", "make it a defect", "owner Jane": change the drafts and run `{{SRE}} plan create` again; it prints a new plan id. Plans are signed — never edit a plan file.

## Common mistakes

- Several outcomes squeezed into one title — split them.
- A service invented from the thread — only profile services are accepted.
- Copying passenger names or PNR locators into a draft — the CLI redacts them, but leave them out to begin with.
