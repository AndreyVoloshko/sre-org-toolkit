"""Subcommand modules. Each exposes register(subparsers, common_parent)."""

from .. import doctor
from . import activity, auth, handoff, plan, reads, snow

REGISTRARS = [doctor.register, auth.register, reads.register, plan.register, snow.register, activity.register,
              handoff.register]
