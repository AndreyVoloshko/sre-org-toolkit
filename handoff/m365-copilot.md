# Handoff prompt for M365 Copilot

Use this when the work is in a Teams thread or an Outlook email. Work IQ is not available, but M365 Copilot can read the
thread you have open.

1. Run `{{SRE}} handoff | pbcopy` (macOS) or `{{SRE_PS}} handoff | Set-Clipboard` (Windows). It prints the prompt below with the team's services filled in.
2. In Teams or Outlook, open Copilot next to the thread or email and paste the prompt.
3. Copy the `sre-items:` block it returns into Copilot (VS Code, CLI) or Claude Code and say "create work items from this".
   The toolkit redacts personal data again before anything reaches Rally.

---

<!-- prompt starts -->
Read this whole conversation. List the concrete work someone agreed to do or that clearly needs doing:
fixes, follow-ups after an incident, requests from other teams, manual steps worth automating.

Reply with only a YAML block in exactly this shape:

```yaml
sre-items:
  - title: "<the outcome, at most 120 characters, e.g. Alert on PNR sync queue lag above 5 min>"
    type: story            # story, defect or task
    service: "<one of: {{SERVICES}}>"
    context: "<why it matters, 1–3 sentences>"
    done: ["<a checkable condition>"]
    owner: "<name or email from the conversation, or empty>"
    source: "<teams: thread title, or email: subject>"
```

Rules:
- One item per outcome. Skip small talk and work that is already finished.
- Never include passenger names, PNR record locators, ticket or card numbers, emails or phone numbers — write [removed].
- If nothing needs tracking, reply `sre-items: []`.
<!-- prompt ends -->
