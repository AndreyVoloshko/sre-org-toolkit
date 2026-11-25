"""Per-invocation context: lazily loads the profile, credentials, HTTP client and tracker."""

from __future__ import annotations

import argparse
from functools import cached_property
from pathlib import Path
from typing import TextIO

from .config import Paths, Profile, UserConfig, load_profile, load_user_config, sre_home
from .credentials import CredentialStore, make_backend
from .http import HttpClient
from .output import Printer
from .redact import Redactor, make_redactor


class Context:
    def __init__(self, args: argparse.Namespace, stdin: TextIO, stdout: TextIO, stderr: TextIO):
        self.args = args
        self.stdin = stdin
        self.out = Printer(stdout, stderr, json_mode=bool(getattr(args, "json", False)))
        self.paths = Paths(sre_home())

    @cached_property
    def user_cfg(self) -> UserConfig:
        return load_user_config(self.paths)

    @cached_property
    def profile(self) -> Profile:
        explicit = getattr(self.args, "profile", None)
        return load_profile(Path(explicit) if explicit else None, user=self.user_cfg)

    @cached_property
    def creds(self) -> CredentialStore:
        self.paths.ensure()
        return CredentialStore(make_backend(self.user_cfg.credentials_backend, self.paths))

    @cached_property
    def http(self) -> HttpClient:
        return HttpClient(self.profile.allowed_hosts(), ca_bundle=self.user_cfg.ca_bundle)

    @cached_property
    def redactor(self) -> Redactor:
        return make_redactor(self.profile)

    @cached_property
    def tracker(self):
        from .adapters import make_tracker
        from .cache import Cache

        self.paths.ensure()
        return make_tracker(self.profile, self.creds, self.http, cache=Cache(self.paths.cache))
