"""The single place for credentials: `sre auth` writes here, every command reads from here.

Resolution order: environment variable (for CI) → the configured backend.
Backends: macOS Keychain, Windows Credential Manager, Linux Secret Service, or a mode-600 file.
Secrets never pass through command-line arguments, logs, plans or output.
"""

from __future__ import annotations

import base64
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Callable, Mapping, Protocol

from .config import Paths, toml_value
from .errors import AuthError, ValidationError

SERVICE = "sre-toolkit"

KNOWN_KEYS: dict[str, str] = {
    "rally.ro": "Rally read-only API key",
    "rally.rw": "Rally full-access API key",
    "snow.user": "ServiceNow username",
    "snow.password": "ServiceNow password",
    "snow.apikey": "ServiceNow API key",
    "toolkit.plan_key": "plan signing key (generated, internal)",
}

ENV_VARS: dict[str, str] = {
    "rally.ro": "SRE_RALLY_KEY_RO",
    "rally.rw": "SRE_RALLY_KEY_RW",
    "snow.user": "SRE_SNOW_USER",
    "snow.password": "SRE_SNOW_PASSWORD",
    "snow.apikey": "SRE_SNOW_API_KEY",
    "toolkit.plan_key": "SRE_PLAN_KEY",
}

Runner = Callable[..., subprocess.CompletedProcess]


class Backend(Protocol):
    name: str

    def available(self) -> bool: ...
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str) -> None: ...
    def delete(self, key: str) -> bool: ...


def _run(runner: Runner, argv: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
    try:
        return runner(argv, input=stdin, capture_output=True, text=True, timeout=30)
    except FileNotFoundError as e:
        raise AuthError(f"credential tool not found: {argv[0]}",
                        hint="Set [credentials] backend = \"file\" in ~/.sre-toolkit/config.toml") from e
    except subprocess.TimeoutExpired as e:
        raise AuthError(f"{argv[0]} did not answer in 30 s",
                        hint="Unlock your keychain or keyring, then retry.") from e


# --------------------------------------------------------------------------- macOS Keychain


class KeychainBackend:
    """macOS Keychain via /usr/bin/security. Values are stored as `b64:<base64>` so `-w` output
    is unambiguous; the secret is sent on stdin (`security -i`), never in argv."""

    name = "keychain"
    NOT_FOUND = 44

    def __init__(self, service: str = SERVICE, keychain: str | None = None, runner: Runner = subprocess.run,
                 binary: str = "/usr/bin/security"):
        self.service = service
        self.keychain = keychain
        self.runner = runner
        self.binary = binary

    def available(self) -> bool:
        return sys.platform == "darwin" and os.path.exists(self.binary)

    def _kc(self) -> list[str]:
        return [self.keychain] if self.keychain else []

    def _fail(self, proc: subprocess.CompletedProcess, action: str) -> AuthError:
        return AuthError(f"Keychain {action} failed (security exit {proc.returncode}): {proc.stderr.strip()}",
                         hint="Unlock your login keychain (open Keychain Access, or run `security unlock-keychain`).")

    def get(self, key: str) -> str | None:
        proc = _run(self.runner, [self.binary, "find-generic-password", "-s", self.service, "-a", key, "-w",
                                  *self._kc()])
        if proc.returncode == self.NOT_FOUND:
            return None
        if proc.returncode != 0:
            raise self._fail(proc, "read")
        raw = proc.stdout.rstrip("\n")
        if raw.startswith("b64:"):
            return base64.b64decode(raw[4:]).decode("utf-8")
        return raw

    def set(self, key: str, value: str) -> None:
        stored = "b64:" + base64.b64encode(value.encode("utf-8")).decode("ascii")
        line = (f'add-generic-password -U -s {self.service} -a {key} -l "SRE toolkit {key}" '
                f"-X {stored.encode('ascii').hex()}")
        if self.keychain:
            line += f' "{self.keychain}"'
        proc = _run(self.runner, [self.binary, "-i"], stdin=line + "\n")
        if proc.returncode != 0 or "error" in (proc.stderr or "").lower():
            raise self._fail(proc, "write")

    def delete(self, key: str) -> bool:
        proc = _run(self.runner, [self.binary, "delete-generic-password", "-s", self.service, "-a", key,
                                  *self._kc()])
        if proc.returncode == self.NOT_FOUND:
            return False
        if proc.returncode != 0:
            raise self._fail(proc, "delete")
        return True


# --------------------------------------------------------------------------- Linux Secret Service


class SecretServiceBackend:
    name = "secret-service"

    def __init__(self, service: str = SERVICE, runner: Runner = subprocess.run):
        self.service = service
        self.runner = runner

    def available(self) -> bool:
        return shutil.which("secret-tool") is not None

    def _attrs(self, key: str) -> list[str]:
        return ["service", self.service, "account", key]

    def get(self, key: str) -> str | None:
        proc = _run(self.runner, ["secret-tool", "lookup", *self._attrs(key)])
        if proc.returncode != 0 or not proc.stdout:
            return None
        return proc.stdout.rstrip("\n")

    def set(self, key: str, value: str) -> None:
        proc = _run(self.runner, ["secret-tool", "store", f"--label=SRE toolkit {key}", *self._attrs(key)],
                    stdin=value)
        if proc.returncode != 0:
            raise AuthError(f"secret-tool store failed: {proc.stderr.strip()}",
                            hint="Is a keyring running? Otherwise set [credentials] backend = \"file\".")

    def delete(self, key: str) -> bool:
        existed = self.get(key) is not None
        _run(self.runner, ["secret-tool", "clear", *self._attrs(key)])
        return existed


# --------------------------------------------------------------------------- Windows Credential Manager


class WinCredBackend:
    """Windows Credential Manager through advapi32 (ctypes). Target name `sre-toolkit:<key>`."""

    name = "wincred"
    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2
    ERROR_NOT_FOUND = 1168

    def available(self) -> bool:
        return sys.platform == "win32"

    def _api(self):
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class CREDENTIALW(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR), ("LastWritten", FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
            ]

        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                     ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
        advapi.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
        advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        advapi.CredFree.argtypes = [ctypes.c_void_p]
        return ctypes, advapi, CREDENTIALW

    @staticmethod
    def _target(key: str) -> str:
        return f"{SERVICE}:{key}"

    def get(self, key: str) -> str | None:
        ctypes, advapi, CREDENTIALW = self._api()
        ptr = ctypes.POINTER(CREDENTIALW)()
        if not advapi.CredReadW(self._target(key), self.CRED_TYPE_GENERIC, 0, ctypes.byref(ptr)):
            err = ctypes.get_last_error()
            if err == self.ERROR_NOT_FOUND:
                return None
            raise AuthError(f"Credential Manager read failed (error {err})")
        try:
            cred = ptr.contents
            blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
            return blob.decode("utf-8")
        finally:
            advapi.CredFree(ptr)

    def set(self, key: str, value: str) -> None:
        ctypes, advapi, CREDENTIALW = self._api()
        data = value.encode("utf-8")
        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        cred = CREDENTIALW()
        cred.Type = self.CRED_TYPE_GENERIC
        cred.TargetName = self._target(key)
        cred.CredentialBlobSize = len(data)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = self.CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = key
        if not advapi.CredWriteW(ctypes.byref(cred), 0):
            raise AuthError(f"Credential Manager write failed (error {ctypes.get_last_error()})")

    def delete(self, key: str) -> bool:
        ctypes, advapi, _ = self._api()
        if advapi.CredDeleteW(self._target(key), self.CRED_TYPE_GENERIC, 0):
            return True
        if ctypes.get_last_error() == self.ERROR_NOT_FOUND:
            return False
        raise AuthError(f"Credential Manager delete failed (error {ctypes.get_last_error()})")


# --------------------------------------------------------------------------- file fallback


class FileBackend:
    """~/.sre-toolkit/credentials.toml, mode 600. Used where no OS keychain is available."""

    name = "file"

    def __init__(self, path: Path):
        self.path = Path(path)

    def available(self) -> bool:
        return True

    def _load(self) -> dict[str, str]:
        if not self.path.is_file():
            return {}
        try:
            data = tomllib.loads(self.path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as e:
            raise AuthError(f"{self.path} is not valid TOML: {e}") from e
        table = data.get("credentials", {})
        return {k: v for k, v in table.items() if isinstance(v, str)} if isinstance(table, dict) else {}

    def _save(self, values: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["# SRE toolkit credentials. Managed by `sre auth`; keep this file private (mode 600).",
                 "[credentials]"]
        lines += [f"{toml_value(k)} = {toml_value(v)}" for k, v in sorted(values.items())]
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".credentials-")
        try:
            os.chmod(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            os.replace(tmp, self.path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        if sys.platform != "win32":
            os.chmod(self.path, 0o600)

    def get(self, key: str) -> str | None:
        return self._load().get(key)

    def set(self, key: str, value: str) -> None:
        values = self._load()
        values[key] = value
        self._save(values)

    def delete(self, key: str) -> bool:
        values = self._load()
        if key not in values:
            return False
        del values[key]
        self._save(values)
        return True


# --------------------------------------------------------------------------- selection and store


BACKENDS = ("auto", "keychain", "wincred", "secret-service", "file")


def make_backend(name: str = "auto", paths: Paths | None = None, runner: Runner = subprocess.run,
                 platform: str = sys.platform) -> Backend:
    name = os.environ.get("SRE_CREDENTIALS_BACKEND") or name or "auto"
    if name not in BACKENDS:
        raise ValidationError(f"unknown credentials backend '{name}'", hint=f"Use one of: {', '.join(BACKENDS)}")
    if name == "auto":
        if platform == "darwin" and shutil.which("security"):
            name = "keychain"
        elif platform == "win32":
            name = "wincred"
        elif shutil.which("secret-tool"):
            name = "secret-service"
        else:
            name = "file"
    if name == "keychain":
        return KeychainBackend(runner=runner)
    if name == "wincred":
        return WinCredBackend()
    if name == "secret-service":
        return SecretServiceBackend(runner=runner)
    if paths is None:
        raise ValidationError("the file backend needs the toolkit home")
    return FileBackend(paths.credentials)


def describe_backend(backend: Backend) -> str:
    return {
        "keychain": "macOS Keychain (service \"sre-toolkit\")",
        "wincred": "Windows Credential Manager (sre-toolkit:*)",
        "secret-service": "the desktop keyring (Secret Service)",
        "file": f"{getattr(backend, 'path', 'credentials.toml')} (mode 600)",
    }.get(backend.name, backend.name)


class CredentialStore:
    def __init__(self, backend: Backend, environ: Mapping[str, str] | None = None):
        self.backend = backend
        self.environ = os.environ if environ is None else environ

    @staticmethod
    def _check_key(key: str) -> None:
        if key not in KNOWN_KEYS:
            raise ValidationError(f"unknown credential '{key}'", hint=f"Known: {', '.join(KNOWN_KEYS)}")

    def get(self, key: str) -> str | None:
        self._check_key(key)
        env = ENV_VARS.get(key)
        if env and self.environ.get(env):
            return self.environ[env]
        return self.backend.get(key)

    def source(self, key: str) -> str | None:
        self._check_key(key)
        env = ENV_VARS.get(key)
        if env and self.environ.get(env):
            return "env"
        return self.backend.name if self.backend.get(key) else None

    def require(self, key: str, purpose: str = "") -> str:
        value = self.get(key)
        if not value:
            reason = f" (needed to {purpose})" if purpose else ""
            raise AuthError(f"{KNOWN_KEYS[key]} is not set{reason}",
                            hint="Run `sre auth` in your own terminal — never through the agent.")
        return value

    def set(self, key: str, value: str) -> None:
        self._check_key(key)
        value = value.strip()
        if not value:
            raise ValidationError(f"{KNOWN_KEYS[key]} is empty")
        if "\n" in value or "\r" in value:
            raise ValidationError(f"{KNOWN_KEYS[key]} must be a single line")
        self.backend.set(key, value)

    def delete(self, key: str) -> bool:
        self._check_key(key)
        return self.backend.delete(key)

    def plan_key(self) -> bytes:
        value = self.get("toolkit.plan_key")
        if not value:
            value = secrets.token_hex(32)
            self.backend.set("toolkit.plan_key", value)
        try:
            key = bytes.fromhex(value)
        except ValueError as e:
            raise AuthError("the plan signing key is not hex",
                            hint="Run `sre auth delete toolkit.plan_key --yes`; a new one is generated.") from e
        if len(key) < 32:
            raise AuthError("the plan signing key is too short")
        return key
