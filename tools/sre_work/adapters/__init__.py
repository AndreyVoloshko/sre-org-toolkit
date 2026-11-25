"""Tracker adapters. Rally now; Jira Cloud implements the same interface later."""

from __future__ import annotations

from ..errors import ValidationError


def make_tracker(profile, creds, http, cache=None):
    if profile.tracker == "rally":
        from .rally import RallyTracker

        return RallyTracker(profile, creds, http, cache=cache)
    raise ValidationError(f"tracker '{profile.tracker}' is not supported yet")
