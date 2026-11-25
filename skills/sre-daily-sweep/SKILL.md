---
name: sre-daily-sweep
description: Use when the user wraps up the day or asks what they forgot to track — "/eod", "end of day", "sweep", "what did I not track today", "log today's work in Rally".
---

# End-of-day sweep

One list, one approval: the day's work becomes updates and new items. Read `references/rules.md` before the first write; the plan format is in `references/plan-input.md`.

## Steps

1. **Collect.**
   - `{{SRE}} activity --since last-sweep --json` — commits, pull requests, agent sessions, and items carried over from the last sweep
   - `{{SRE}} mine --json` — my open items
   - `{{SRE}} snow mine --since last-sweep --json` — only when `{{SRE}} profile --json` shows `servicenow_enabled: true`
   - anything the user pastes (threads, emails)
2. **Match** each piece of work to an open item: first by ID (`ids` fields, branch names), then by title. Decide one action per piece:
   - **update** — progress on an existing item: state, comment, PR link
   - **create** — real work with no item: an incident follow-up, toil, a request
   - **skip** — noise: typo fixes, local experiments, work already logged
3. **Proposal.** Show one numbered table — `#  action  item / new title  reason` — and ask which to drop ("drop 3", "skip 2 and 5"). Carried-over items appear here again.
4. **Plan.** Everything kept goes into ONE `{{SRE}} plan create --file -` with `create` and `update` lists. Reply with the preview in a code block, unchanged, then "Apply plan p-xxxxxx?".
5. **Apply** only after an explicit yes for that plan id: `{{SRE}} apply <plan-id>`.
6. **Carry over** what was skipped, so the next sweep shows it again — run this even when nothing was applied; `[]` when nothing was skipped:

   ```bash
   {{SRE}} carryover save --file - <<'EOF'
   [{"summary": "Investigate the flaky search contract test", "source": {"kind": "session", "ref": "pnr-search"}}]
   EOF
   ```

7. **Report** the applied IDs and the number of items carried over.

## Common mistakes

- Separate plans per item — the point is one approval for the day.
- Creating items for commits that already reference an item ID — those are updates.
- Forgetting `carryover save` — skipped work then disappears from the next sweep.
