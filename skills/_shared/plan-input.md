# Plan input format

`{{SRE}} plan create --file -` reads one JSON object from stdin with a `create` list, an `update` list, or both. One plan holds at most 10 operations.

Bash / zsh:

```bash
{{SRE}} plan create --file - <<'EOF'
{"create": [ ... ], "update": [ ... ]}
EOF
```

PowerShell:

```powershell
@'
{"create": [ ... ], "update": [ ... ]}
'@ | {{SRE_PS}} plan create --file -
```

## create entries

| Field | Required | Rule |
|---|---|---|
| `type` | yes | `story`, `defect` or `task` |
| `title` | yes | the outcome, ≤ 120 characters |
| `context` | yes | why the item exists, a few sentences of markdown |
| `done_criteria` | stories and defects | list of checkable conditions |
| `service` | yes | exactly one of the profile `services` |
| `tags` | no | only profile `tags` |
| `source` | yes | `{"kind": "thread|email|incident|session|pr|manual", "ref": "…", "note": "…"}` |
| `parent` | tasks | a story or defect ID for a task; for a story a TF/FEA or story ID — omitted, the profile's default parent for the tags is used |
| `owner` | no | Rally username or email; default is the user |
| `iteration` | no | `current` (default), `next` or `none` |
| `estimate` | no | number |

## update entries

| Field | Meaning |
|---|---|
| `id` | required: US…, DE…, TA… |
| `state` | a profile state or alias: `done`, `wip`, `In-Progress`, … |
| `block` | mark blocked; the value is the reason (required) |
| `unblock` | `true` |
| `comment` | text for the item's Discussion |
| `pr_url`, `pr_title` | link a pull request |

## Example

```json
{
  "create": [
    {
      "type": "story",
      "title": "Alert on PNR sync queue lag above 5 min",
      "context": "Lag spikes went unnoticed during the last incident.",
      "done_criteria": ["Alert with runbook link", "Verified in staging"],
      "service": "PNR Sync",
      "tags": ["incident-followup", "reliability"],
      "source": {"kind": "incident", "ref": "INC0123456"}
    }
  ],
  "update": [
    {"id": "US1234", "state": "done", "pr_url": "https://github.com/sabre/pnr-sync/pull/87"},
    {"id": "DE456", "block": "waiting on networking change CHG0031337"}
  ]
}
```
