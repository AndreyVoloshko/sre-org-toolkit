# Extraction evals

Do the skills turn real threads into the drafts an engineer would write? The pilot bar is **15 of 20** cases passing
in Copilot and in Claude Code.

## Cases

`cases/NNN-<slug>.json` — one anonymized thread, email or incident per file:

```json
{
  "id": "004",
  "description": "what this case tests",
  "input": "the anonymized text, exactly as an engineer would paste it",
  "expected": {
    "items": [
      {"type": "story", "service": "PNR Sync", "tags": ["reliability"],
       "title_keywords": ["alert", "lag"], "source_kind": "thread"}
    ]
  }
}
```

The three cases here are synthetic. Replace them with 20 real threads after manual anonymization: no passenger data, no
PNR locators, no real names.

## Running

1. For each case, start a fresh chat in the client under test and say: "Create work items from this:" followed by the
   case `input`. Let it run up to the preview, and do **not** approve the plan.
2. Copy the plan the preview names into the results folder under the case id:

   ```bash
   mkdir -p evals/results/claude
   cp ~/.sre-toolkit/plans/p-7f3a1c.json evals/results/claude/004.json
   ```

   (A drafts JSON file — what the agent piped into `sre plan create` — works too.)
3. Score:

   ```bash
   python3 evals/score.py --results evals/results/claude
   ```

Per item it checks type, service, tags, title keywords (at least half), done criteria for stories and defects, and the
source kind; per case, the number of items. A failing line says which field differed. Keep results per client
(`results/claude`, `results/copilot-cli`, `results/vscode`).
