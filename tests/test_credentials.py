import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import TempHome


class FakeRunner:
    """Records subprocess calls; answers from a queue of (returncode, stdout, stderr)."""

    def __init__(self, *results):
        self.calls = []
        self.results = list(results)

    def __call__(self, argv, **kwargs):
        self.calls.append({"argv": list(argv), "input": kwargs.get("input")})
        code, out, err = self.results.pop(0) if self.results else (0, "", "")
        return subprocess.CompletedProcess(argv, code, out, err)


class StoreTests(unittest.TestCase):
    def test_env_beats_backend(self):
        from sre_work.credentials import CredentialStore, FileBackend

        with TempHome(credentials=False) as home:
            backend = FileBackend(home.tmp / "c.toml")
            backend.set("rally.ro", "from-file")
            store = CredentialStore(backend, environ={"SRE_RALLY_KEY_RO": "from-env"})
            self.assertEqual(store.get("rally.ro"), "from-env")
            self.assertEqual(store.source("rally.ro"), "env")
            store = CredentialStore(backend, environ={})
            self.assertEqual(store.get("rally.ro"), "from-file")
            self.assertEqual(store.source("rally.ro"), "file")
            self.assertIsNone(store.source("rally.rw"))

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_file_backend_roundtrip_and_mode(self):
        from sre_work.credentials import FileBackend

        with TempHome(credentials=False) as home:
            path = home.tmp / "sub" / "credentials.toml"
            b = FileBackend(path)
            self.assertIsNone(b.get("rally.ro"))
            tricky = 'p"a\\ss wörd'
            b.set("snow.password", tricky)
            b.set("rally.ro", "_abc")
            self.assertEqual(b.get("snow.password"), tricky)
            self.assertEqual(b.get("rally.ro"), "_abc")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertTrue(b.delete("rally.ro"))
            self.assertFalse(b.delete("rally.ro"))
            self.assertIsNone(b.get("rally.ro"))
            self.assertEqual(b.get("snow.password"), tricky)

    def test_require_missing_raises_auth_error_with_hint(self):
        from sre_work.credentials import CredentialStore, FileBackend
        from sre_work.errors import AuthError

        with TempHome(credentials=False) as home:
            store = CredentialStore(FileBackend(home.tmp / "c.toml"), environ={})
            with self.assertRaises(AuthError) as cm:
                store.require("rally.rw", "write to Rally")
            self.assertEqual(cm.exception.exit_code, 3)
            self.assertIn("sre auth", cm.exception.hint)
            self.assertIn("write to Rally", cm.exception.message)

    def test_set_rejects_unknown_key_empty_and_multiline(self):
        from sre_work.credentials import CredentialStore, FileBackend
        from sre_work.errors import ValidationError

        with TempHome(credentials=False) as home:
            store = CredentialStore(FileBackend(home.tmp / "c.toml"), environ={})
            for key, value in (("rally.admin", "x"), ("rally.ro", "  "), ("rally.ro", "a\nb")):
                with self.subTest(key=key, value=value):
                    with self.assertRaises(ValidationError):
                        store.set(key, value)
            store.set("rally.ro", "  _key  \n")
            self.assertEqual(store.get("rally.ro"), "_key")

    def test_plan_key_created_once(self):
        from sre_work.credentials import CredentialStore, FileBackend

        with TempHome(credentials=False) as home:
            store = CredentialStore(FileBackend(home.tmp / "c.toml"), environ={})
            first = store.plan_key()
            self.assertEqual(len(first), 32)
            self.assertEqual(store.plan_key(), first)
            self.assertEqual(CredentialStore(FileBackend(home.tmp / "c.toml"), environ={}).plan_key(), first)


class KeychainBackendTests(unittest.TestCase):
    def test_set_sends_secret_on_stdin_never_in_argv(self):
        from sre_work.credentials import KeychainBackend

        runner = FakeRunner((0, "", ""))
        KeychainBackend(runner=runner).set("rally.ro", "_SECRET_value")
        call = runner.calls[0]
        self.assertEqual(call["argv"], ["/usr/bin/security", "-i"])
        self.assertNotIn("_SECRET_value", " ".join(call["argv"]))
        self.assertIn("add-generic-password -U -s sre-toolkit -a rally.ro", call["input"])
        hex_value = call["input"].split(" -X ")[1].split()[0]
        stored = bytes.fromhex(hex_value).decode()
        self.assertTrue(stored.startswith("b64:"))
        self.assertNotIn("_SECRET_value", call["input"])

    def test_get_decodes_and_handles_missing(self):
        from sre_work.credentials import KeychainBackend

        runner = FakeRunner((0, "b64:X1NFQ1JFVA==\n", ""), (44, "", "not found"), (0, "plainvalue\n", ""))
        kc = KeychainBackend(runner=runner)
        self.assertEqual(kc.get("rally.ro"), "_SECRET")
        self.assertEqual(runner.calls[0]["argv"],
                         ["/usr/bin/security", "find-generic-password", "-s", "sre-toolkit", "-a", "rally.ro", "-w"])
        self.assertIsNone(kc.get("rally.rw"))
        self.assertEqual(kc.get("snow.user"), "plainvalue")

    def test_locked_keychain_raises_auth_error(self):
        from sre_work.credentials import KeychainBackend
        from sre_work.errors import AuthError

        runner = FakeRunner((36, "", "User interaction is not allowed."))
        with self.assertRaises(AuthError) as cm:
            KeychainBackend(runner=runner).get("rally.ro")
        self.assertIn("unlock", cm.exception.hint.lower())

    def test_delete(self):
        from sre_work.credentials import KeychainBackend

        runner = FakeRunner((0, "password has been deleted.", ""), (44, "", ""))
        kc = KeychainBackend(runner=runner)
        self.assertTrue(kc.delete("rally.ro"))
        self.assertFalse(kc.delete("rally.ro"))

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("security"), "macOS Keychain only")
    def test_real_temp_keychain_roundtrip(self):
        from sre_work.credentials import KeychainBackend

        tmp = tempfile.mkdtemp(prefix="sre-kc-")
        path = os.path.join(tmp, "test.keychain-db")
        subprocess.run(["security", "create-keychain", "-p", "t", path], check=True)
        try:
            subprocess.run(["security", "unlock-keychain", "-p", "t", path], check=True)
            kc = KeychainBackend(service="sre-toolkit-test", keychain=path)
            secret = 'v "q" \\ ünï 7f3a'
            kc.set("rally.ro", secret)
            self.assertEqual(kc.get("rally.ro"), secret)
            kc.set("rally.ro", "second")
            self.assertEqual(kc.get("rally.ro"), "second")
            self.assertTrue(kc.delete("rally.ro"))
            self.assertIsNone(kc.get("rally.ro"))
        finally:
            subprocess.run(["security", "delete-keychain", path], check=False)
            shutil.rmtree(tmp, ignore_errors=True)


class OtherBackendTests(unittest.TestCase):
    def test_secret_service_commands(self):
        from sre_work.credentials import SecretServiceBackend

        # store, lookup ro, lookup rw (missing), then delete = lookup + clear
        runner = FakeRunner((0, "", ""), (0, "s3cret", ""), (1, "", ""), (0, "s3cret", ""), (0, "", ""))
        ss = SecretServiceBackend(runner=runner)
        ss.set("rally.ro", "s3cret")
        self.assertEqual(runner.calls[0]["argv"][:2], ["secret-tool", "store"])
        self.assertEqual(runner.calls[0]["input"], "s3cret")
        self.assertNotIn("s3cret", runner.calls[0]["argv"])
        self.assertEqual(ss.get("rally.ro"), "s3cret")
        self.assertEqual(runner.calls[1]["argv"], ["secret-tool", "lookup", "service", "sre-toolkit", "account", "rally.ro"])
        self.assertIsNone(ss.get("rally.rw"))
        self.assertTrue(ss.delete("rally.ro"))

    def test_make_backend_selection(self):
        from sre_work.config import Paths
        from sre_work.credentials import make_backend
        from sre_work.errors import ValidationError

        with TempHome(credentials=False) as home:
            paths = Paths(home.path)
            os.environ.pop("SRE_CREDENTIALS_BACKEND", None)
            with mock.patch("shutil.which", return_value="/usr/bin/security"):
                self.assertEqual(make_backend("auto", paths, platform="darwin").name, "keychain")
            with mock.patch("shutil.which", return_value=None):
                self.assertEqual(make_backend("auto", paths, platform="linux").name, "file")
            self.assertEqual(make_backend("file", paths).name, "file")
            os.environ["SRE_CREDENTIALS_BACKEND"] = "file"
            self.assertEqual(make_backend("keychain", paths, platform="darwin").name, "file")
            del os.environ["SRE_CREDENTIALS_BACKEND"]
            with self.assertRaises(ValidationError):
                make_backend("vault", paths, platform="darwin")

    def test_wincred_unavailable_off_windows(self):
        from sre_work.credentials import WinCredBackend

        if sys.platform != "win32":
            self.assertFalse(WinCredBackend().available())


if __name__ == "__main__":
    unittest.main()
