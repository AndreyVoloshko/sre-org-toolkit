import json
import unittest
from unittest import mock

from tests.helpers import TempHome, TtyStringIO, run_cli


def file_store(home):
    from sre_work.config import Paths
    from sre_work.credentials import CredentialStore, FileBackend

    return CredentialStore(FileBackend(Paths(home.path).credentials), environ={})


class AuthCommandTests(unittest.TestCase):
    def test_set_refuses_without_tty(self):
        with TempHome(credentials=False):
            code, out, err = run_cli(["auth", "set", "rally.ro"])
            self.assertEqual(code, 2)
            self.assertIn("own terminal", err)

    def test_set_stdin_stores_without_echo(self):
        with TempHome(credentials=False) as home:
            code, out, err = run_cli(["auth", "set", "rally.ro", "--stdin", "--no-check"], stdin="_abcSECRET\n")
            self.assertEqual(code, 0, err)
            self.assertNotIn("_abcSECRET", out + err)
            self.assertEqual(file_store(home).get("rally.ro"), "_abcSECRET")

    def test_stdin_rejects_two_lines(self):
        with TempHome(credentials=False):
            code, _, _ = run_cli(["auth", "set", "rally.ro", "--stdin", "--no-check"], stdin="a\nb\n")
            self.assertEqual(code, 2)

    def test_wizard_prompts_each_key_and_keeps_blank(self):
        with TempHome(credentials=False) as home:
            # rally.ro set; rally.rw and snow.password kept (blank); snow.user via input() kept
            answers = iter(["_roKEY", "", ""])
            with mock.patch("sre_work.commands.auth.getpass.getpass", side_effect=lambda prompt="": next(answers)), \
                 mock.patch("builtins.input", return_value=""):
                code, out, err = run_cli(["auth", "--no-check"], stdin=TtyStringIO(""))
            self.assertEqual(code, 0, err)
            store = file_store(home)
            self.assertEqual(store.get("rally.ro"), "_roKEY")
            self.assertIsNone(store.get("rally.rw"))
            self.assertNotIn("_roKEY", out + err)

    def test_status_json_never_prints_values(self):
        with TempHome(credentials=False, env={"SRE_RALLY_KEY_RW": "_fromENV"}) as home:
            file_store(home).set("rally.ro", "_fileVALUE")
            code, out, _ = run_cli(["auth", "status", "--json"])
            self.assertEqual(code, 0)
            self.assertNotIn("_fileVALUE", out)
            self.assertNotIn("_fromENV", out)
            rows = {r["key"]: r for r in json.loads(out)["credentials"]}
            self.assertEqual(rows["rally.ro"]["source"], "file")
            self.assertTrue(rows["rally.ro"]["set"])
            self.assertEqual(rows["rally.rw"]["source"], "env")
            self.assertFalse(rows["snow.apikey"]["set"])
            self.assertEqual(json.loads(out)["backend"], "file")

    def test_delete_needs_confirmation(self):
        with TempHome(credentials=False) as home:
            file_store(home).set("rally.ro", "_x")
            code, _, err = run_cli(["auth", "delete", "rally.ro"])
            self.assertEqual(code, 2)
            self.assertIsNotNone(file_store(home).get("rally.ro"))
            code, _, _ = run_cli(["auth", "delete", "rally.ro", "--yes"])
            self.assertEqual(code, 0)
            self.assertIsNone(file_store(home).get("rally.ro"))

    def test_unknown_key_rejected(self):
        with TempHome(credentials=False):
            code, _, _ = run_cli(["auth", "set", "rally.admin", "--stdin", "--no-check"], stdin="x\n")
            self.assertEqual(code, 2)

    def test_set_is_audited_without_value(self):
        with TempHome(credentials=False) as home:
            run_cli(["auth", "set", "rally.ro", "--stdin", "--no-check"], stdin="_auditSECRET\n")
            line = (home.path / "audit.jsonl").read_text(encoding="utf-8").strip()
            entry = json.loads(line)
            self.assertEqual(entry["event"], "auth.set")
            self.assertEqual(entry["fields"], ["rally.ro"])
            self.assertNotIn("_auditSECRET", line)


class AuditTests(unittest.TestCase):
    def test_audit_has_no_field_text(self):
        from sre_work import audit
        from sre_work.config import Paths

        with TempHome() as home:
            paths = Paths(home.path)
            audit.record(paths, event="apply.create", user="jdoe", plan_id="p-abc123", op="create",
                         target="story", item_id="US1", fields=["Name", "Description"], plan_sha256="ff")
            entry = json.loads(paths.audit.read_text(encoding="utf-8"))
            self.assertEqual(entry["fields"], ["Name", "Description"])
            self.assertEqual(entry["item_id"], "US1")
            self.assertEqual(set(entry), {"ts", "event", "user", "plan_id", "op", "target", "item_id",
                                          "fields", "plan_sha256", "result", "error"})


if __name__ == "__main__":
    unittest.main()
