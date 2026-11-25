# Examples: input → drafts

All names and numbers are fictional. Services and tags must come from the team profile (`{{SRE}} profile --json`); the ones below are the test profile's.

## 1. A Teams thread with two pieces of work

Input (pasted):

> **Marta:** PNR sync lagged 20 min last night and nobody got paged.
> **Tom:** We should alert on queue lag. 5 min threshold? I can take it.
> **Marta:** Also the restart runbook still points at the old cluster.

```json
{
  "create": [
    {
      "type": "story",
      "title": "Alert on PNR sync queue lag above 5 min",
      "context": "The sync queue lagged 20 minutes overnight without a page. An alert on lag would have caught it early.",
      "done_criteria": ["Alert fires when lag exceeds 5 min", "Alert links the runbook", "Verified in staging"],
      "service": "PNR Sync",
      "owner": "tom@example.com",
      "tags": ["reliability"],
      "source": {"kind": "thread", "ref": "teams: PNR sync lag overnight"}
    },
    {
      "type": "task",
      "title": "Point the PNR sync restart runbook at the current cluster",
      "context": "The runbook still references the decommissioned cluster.",
      "service": "PNR Sync",
      "parent": "US1234",
      "tags": ["toil"],
      "source": {"kind": "thread", "ref": "teams: PNR sync lag overnight"}
    }
  ]
}
```

The task needs a parent story; ask the user which one if the thread does not say.

## 2. An incident follow-up

`{{SRE}} snow get INC0123456 --json` returned a resolved P2: search served stale PNR status for 40 minutes after a cache node failed.

```json
{
  "create": [
    {
      "type": "defect",
      "title": "PNR search serves stale status after a cache node fails",
      "context": "INC0123456: after a cache node failure, search kept returning stale PNR status for 40 minutes until a manual flush.",
      "done_criteria": ["Failover invalidates affected cache entries", "Chaos test covers a cache node loss"],
      "service": "PNR Search",
      "tags": ["incident-followup"],
      "source": {"kind": "incident", "ref": "INC0123456", "note": "P2, resolved"}
    }
  ]
}
```

## 3. An `sre-items:` block from M365 Copilot

```yaml
sre-items:
  - title: "Automate the weekly ticketing certificate check"
    type: story
    service: "Ticketing"
    context: "Done by hand every Monday; missed twice this quarter."
    done: ["Check runs on a schedule", "Failure opens an alert"]
    owner: ""
    source: "email: Cert renewal reminder"
```

becomes

```json
{
  "create": [
    {
      "type": "story",
      "title": "Automate the weekly ticketing certificate check",
      "context": "Done by hand every Monday; missed twice this quarter.",
      "done_criteria": ["Check runs on a schedule", "Failure opens an alert"],
      "service": "Ticketing",
      "tags": ["automation", "toil"],
      "source": {"kind": "email", "ref": "Cert renewal reminder"}
    }
  ]
}
```

An empty `owner` means the user.
