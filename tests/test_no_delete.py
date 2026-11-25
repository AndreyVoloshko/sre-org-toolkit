"""The toolkit can never delete anything in Rally or ServiceNow (docs/mvp-spec.md, Boundaries)."""

import inspect
import re
import unittest

from tests import TOOLS


class NoDeleteTests(unittest.TestCase):
    def test_no_delete_request_anywhere_in_the_code(self):
        # HTTP methods are upper case; `sre auth delete` (a local keychain entry) is not a request.
        pattern = re.compile(r"""["']DELETE["']|method\s*=\s*["'](?i:delete)["']|\.delete_json\(|_request\(\s*["']DELETE""")
        offenders = []
        for path in sorted(TOOLS.rglob("*.py")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{path.relative_to(TOOLS)}:{n}: {line.strip()}")
        self.assertEqual(offenders, [])

    def test_http_client_refuses_delete(self):
        from sre_work.errors import SreError
        from sre_work.http import ALLOWED_METHODS, HttpClient

        self.assertEqual(ALLOWED_METHODS, frozenset({"GET", "POST"}))
        client = HttpClient({"rally1.rallydev.com"}, transport=lambda req: self.fail("must not send"))
        with self.assertRaises(SreError):
            client._request("DELETE", "https://rally1.rallydev.com/slm/webservice/v2.0/defect/1", None, None, None)

    def test_adapters_have_no_delete_methods(self):
        from sre_work.adapters.rally import RallyTracker
        from sre_work.adapters.servicenow import ServiceNow

        for cls in (RallyTracker, ServiceNow):
            names = [n for n, _ in inspect.getmembers(cls, inspect.isfunction)]
            self.assertFalse([n for n in names if "delete" in n.lower() or "remove" in n.lower()], cls.__name__)


if __name__ == "__main__":
    unittest.main()
