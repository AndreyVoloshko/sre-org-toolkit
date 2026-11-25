---
name: sre-log-progress
description: Use when the user reports progress on an existing Rally item — "US1234 done", "DE456 blocked on networking", "unblock TA55", "link PR #87 to US1234", "comment on US1234", "start US1300" — or a pull request for a tracked item was just opened or merged.
---

# Log progress on a Rally item

Read `references/rules.md` before the first write. Several items at once use `references/plan-input.md`.

## Steps

1. **Which item.** Take the ID the user gave (US…, DE…, TA…). If none: look for one in the branch name (`git branch --show-current`, e.g. `US1234-retry-backoff`) and confirm it with the user. Never guess an ID.
2. **Check it.** `{{SRE}} get <ID> --json`. If its owner is someone else and the user did not name this ID explicitly, ask before planning.
3. **Map the request to flags:**

   | The user says | Flag |
   |---|---|
   | done, finished, merged | `--state done` |
   | started, working on it | `--state wip` |
   | blocked because X | `--block "X"` — ask for the reason if it is missing |
   | unblocked | `--unblock` |
   | a note, an update | `--comment "…"` |
   | a pull request | `--link-pr <url> --pr-title "…"` (current branch: `gh pr view --json url,title`) |

   The CLI maps words like "done" to the profile's states and rejects states the item type does not have.
4. **Plan.** `{{SRE}} plan update <ID> <flags>` — combine flags for one item in one plan. For several items, use one `{{SRE}} plan create --file -` with an `update` list.
5. **Preview.** Reply with the CLI output in a code block, unchanged, then "Apply plan p-xxxxxx?".
6. **Apply** only after an explicit yes for that plan id: `{{SRE}} apply <plan-id>`. Report the result line.

## Common mistakes

- Marking a story done while its tasks are open — mention the open tasks from `get` before planning.
- A blocker without a reason — the CLI refuses it; ask the user what they are waiting for.
- "Done" on someone else's item because it appeared in a thread — only items the user names.
