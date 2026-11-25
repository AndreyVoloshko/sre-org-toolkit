---
name: sre-my-work
description: Use when the user asks what they are working on, what is on their plate or blocked, what is in the sprint, or wants a standup update — "standup", "what did I do yesterday", "my items", "what's next".
---

# My work and standup

Read-only: nothing here changes Rally and nothing needs approval.

## Steps

1. Collect (run them together when the client allows):
   - `{{SRE}} mine --json` — my open items; add `--iteration current` for "this sprint"
   - `{{SRE}} iteration --json` — the current iteration and its blockers
   - `{{SRE}} activity --since yesterday --json` — my commits, pull requests and agent sessions since the previous working day, plus items carried over from the last sweep
2. **"What am I working on"** — my open items, blocked first, then In-Progress, then the rest; one line each.
3. **Standup** — exactly three sections:
   - **Yesterday:** what moved — commits and PRs mapped to item IDs (their `ids` fields), items that changed state.
   - **Today:** my In-Progress items, then the next Defined items of the current iteration.
   - **Blockers:** my blocked items with their reason, or "none".
4. Every line carries an item ID or a link. Work without an ID gets "(not tracked)"; offer to capture it with the `sre-capture-work` skill.

## Format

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
