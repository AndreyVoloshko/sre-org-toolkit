"""`sre handoff`: the M365 Copilot prompt with the team's services filled in (pipe it to the clipboard)."""

from __future__ import annotations

import argparse
import re

from ..config import PLACEHOLDER, toolkit_root
from ..errors import ValidationError


def register(sub, common) -> None:
    p = sub.add_parser("handoff", parents=[common], help="print the M365 Copilot prompt for Teams threads and emails")
    p.set_defaults(func=cmd_handoff)


def cmd_handoff(ctx, args: argparse.Namespace) -> int:
    source = (toolkit_root() / "handoff" / "m365-copilot.md").read_text(encoding="utf-8")
    m = re.search(r"<!-- prompt starts -->\n(.*?)\n<!-- prompt ends -->", source, re.S)
    if not m:
        raise ValidationError("handoff/m365-copilot.md has no prompt markers")
    services = [s for s in ctx.profile.services if not PLACEHOLDER.match(s)]
    prompt = m.group(1).replace("{{SERVICES}}", ", ".join(services) if services else "the team's business services")
    ctx.out.emit({"prompt": prompt}, prompt)
    return 0
