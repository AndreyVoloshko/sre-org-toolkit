"""Shared test utilities: an isolated toolkit home and a CLI runner."""

from __future__ import annotations

import io
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from tests import ROOT

FIXTURES = ROOT / "tests" / "fixtures"
TEST_PROFILE = FIXTURES / "profile-test.toml"
SHIPPED_PROFILE = ROOT / "profiles" / "pnr-sre.toml"

RO_KEY = "_ro0000000000000000000000000000000000000000"
RW_KEY = "_rw1111111111111111111111111111111111111111"
PLAN_KEY = "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff"


class TempHome:
    """An isolated ~/.sre-toolkit with the test profile and test credentials in env.

    Usage:
        with TempHome() as home:
            home.path  # Path of the toolkit home
    """

    def __init__(self, profile: Path | None = TEST_PROFILE, env: dict[str, str] | None = None,
                 credentials: bool = True):
        self.profile = profile
        self.extra_env = dict(env or {})
        self.credentials = credentials
        self._tmp: str | None = None
        self._patch = None
        self.path: Path = Path()

    def __enter__(self) -> "TempHome":
        self._tmp = tempfile.mkdtemp(prefix="sre-test-")
        self.path = Path(self._tmp) / "home"
        env = {
            "SRE_HOME": str(self.path),
            "SRE_CREDENTIALS_BACKEND": "file",
        }
        if self.profile is not None:
            env["SRE_PROFILE"] = str(self.profile)
        if self.credentials:
            env.update({"SRE_RALLY_KEY_RO": RO_KEY, "SRE_RALLY_KEY_RW": RW_KEY,
                        "SRE_PLAN_KEY": PLAN_KEY, "SRE_SNOW_USER": "jdoe",
                        "SRE_SNOW_PASSWORD": "pw-not-real"})
        env.update(self.extra_env)
        cleaned = {k: v for k, v in os.environ.items()
                   if not k.startswith("SRE_") and k not in ("COPILOT_HOME", "CLAUDE_CONFIG_DIR")}
        cleaned.update(env)
        self._patch = mock.patch.dict(os.environ, cleaned, clear=True)
        self._patch.start()
        return self

    def __exit__(self, *exc) -> None:
        if self._patch is not None:
            self._patch.stop()
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)

    @property
    def tmp(self) -> Path:
        assert self._tmp is not None
        return Path(self._tmp)


class TtyStringIO(io.StringIO):
    """A stdin double that claims to be a terminal."""

    def isatty(self) -> bool:  # noqa: D401
        return True


def run_cli(argv: list[str], stdin: str | io.StringIO = "") -> tuple[int, str, str]:
    """Run the CLI in-process; return (exit code, stdout, stderr)."""
    from sre_work import cli

    out, err = io.StringIO(), io.StringIO()
    source = stdin if isinstance(stdin, io.StringIO) else io.StringIO(stdin)
    code = cli.main(argv, stdin=source, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()
