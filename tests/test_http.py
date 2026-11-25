import json
import ssl
import unittest
import urllib.error
from urllib.parse import parse_qs, urlparse


class FakeTransport:
    def __init__(self, *responses):
        from sre_work.http import Response

        self.requests = []
        self.responses = [r if isinstance(r, (Response, BaseException)) else Response(*r) for r in responses]

    def __call__(self, req):
        self.requests.append(req)
        r = self.responses.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r


def ok(data, status=200, headers=None):
    from sre_work.http import Response

    return Response(status, headers or {}, json.dumps(data).encode())


def client(transport, **kw):
    from sre_work.http import HttpClient

    return HttpClient({"rally1.rallydev.com"}, transport=transport, sleep=kw.pop("sleep", lambda s: None), **kw)


URL = "https://rally1.rallydev.com/slm/webservice/v2.0/user"


class HttpClientTests(unittest.TestCase):
    def test_rejects_host_not_in_allowlist(self):
        from sre_work.errors import ApiError

        t = FakeTransport()
        with self.assertRaises(ApiError):
            client(t).get_json("https://evil.example.com/x")
        self.assertEqual(t.requests, [])

    def test_rejects_http_scheme(self):
        from sre_work.errors import ApiError

        t = FakeTransport()
        with self.assertRaises(ApiError):
            client(t).get_json("http://rally1.rallydev.com/slm/webservice/v2.0/user")
        self.assertEqual(t.requests, [])

    def test_only_get_and_post_exist(self):
        from sre_work.errors import SreError
        from sre_work.http import HttpClient

        for name in ("delete", "put", "patch", "delete_json", "put_json"):
            self.assertFalse(hasattr(HttpClient, name), name)
        with self.assertRaises(SreError):
            client(FakeTransport(ok({})))._request("PUT", URL, None, None, None)

    def test_params_and_headers_sent(self):
        t = FakeTransport(ok({"User": {}}))
        client(t).get_json(URL, params={"query": '(Name = "x y")', "fetch": "a,b"}, headers={"ZSESSIONID": "k"})
        req = t.requests[0]
        self.assertEqual(req.method, "GET")
        q = parse_qs(urlparse(req.url).query)
        self.assertEqual(q["query"], ['(Name = "x y")'])
        self.assertEqual(q["fetch"], ["a,b"])
        self.assertEqual(req.headers["ZSESSIONID"], "k")
        self.assertEqual(req.headers["Accept"], "application/json")
        self.assertTrue(req.headers["User-Agent"].startswith("sre-toolkit/"))
        self.assertIsNone(req.body)

    def test_post_sends_json_body(self):
        t = FakeTransport(ok({"CreateResult": {}}))
        client(t).post_json(URL, {"Defect": {"Name": "Zażółć"}})
        req = t.requests[0]
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.headers["Content-Type"], "application/json")
        self.assertEqual(json.loads(req.body.decode("utf-8")), {"Defect": {"Name": "Zażółć"}})

    def test_get_retries_on_503_then_succeeds(self):
        slept = []
        t = FakeTransport((503, {"Retry-After": "1"}, b""), ok({"ok": 1}))
        self.assertEqual(client(t, sleep=slept.append).get_json(URL), {"ok": 1})
        self.assertEqual(len(t.requests), 2)
        self.assertEqual(slept, [1.0])

    def test_get_gives_up_after_retries(self):
        from sre_work.errors import ApiError

        t = FakeTransport((503, {}, b""), (503, {}, b""), (503, {}, b""))
        with self.assertRaises(ApiError):
            client(t, retries=2).get_json(URL)
        self.assertEqual(len(t.requests), 3)

    def test_post_never_retries(self):
        from sre_work.errors import ApiError

        t = FakeTransport((503, {}, b""), ok({}))
        with self.assertRaises(ApiError):
            client(t).post_json(URL, {"x": 1})
        self.assertEqual(len(t.requests), 1)

    def test_401_raises_auth_error(self):
        from sre_work.errors import AuthError

        with self.assertRaises(AuthError) as cm:
            client(FakeTransport((401, {}, b"<html>Unauthorized</html>"))).get_json(URL)
        self.assertEqual(cm.exception.exit_code, 3)

    def test_500_raises_api_error_with_body_message(self):
        from sre_work.errors import ApiError

        body = json.dumps({"QueryResult": {"Errors": ["Could not parse query"], "Warnings": []}}).encode()
        with self.assertRaises(ApiError) as cm:
            client(FakeTransport((500, {}, body))).get_json(URL)
        self.assertIn("Could not parse query", cm.exception.message)
        self.assertEqual(cm.exception.status, 500)

    def test_ssl_error_has_ca_hint(self):
        from sre_work.errors import ApiError

        err = urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))
        with self.assertRaises(ApiError) as cm:
            client(FakeTransport(err)).get_json(URL)
        self.assertIn("ca_bundle", cm.exception.hint)

    def test_url_error_is_api_error_with_host(self):
        from sre_work.errors import ApiError

        with self.assertRaises(ApiError) as cm:
            client(FakeTransport(urllib.error.URLError("nodename nor servname provided"))).get_json(URL)
        self.assertIn("rally1.rallydev.com", cm.exception.message)

    def test_invalid_json_response_is_api_error(self):
        from sre_work.errors import ApiError
        from sre_work.http import Response

        with self.assertRaises(ApiError):
            client(FakeTransport(Response(200, {}, b"<html>proxy login</html>"))).get_json(URL)


class RichTextTests(unittest.TestCase):
    def test_to_html_escapes_markup(self):
        from sre_work.richtext import to_html

        html = to_html('<script>alert(1)</script> & "quotes"')
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&amp;", html)

    def test_to_html_lists_and_paragraphs(self):
        from sre_work.richtext import to_html

        self.assertEqual(to_html("a\n\n- b\n- c"), "<p>a</p><ul><li>b</li><li>c</li></ul>")
        self.assertEqual(to_html("line1\nline2"), "<p>line1<br>line2</p>")
        self.assertEqual(to_html("1. one\n2. two"), "<ol><li>one</li><li>two</li></ol>")

    def test_to_html_inline_code_bold_and_links(self):
        from sre_work.richtext import to_html

        self.assertEqual(to_html("use `kubectl` **now**"), "<p>use <code>kubectl</code> <b>now</b></p>")
        self.assertEqual(
            to_html("See https://x.com/a?b=1&c=2."),
            '<p>See <a href="https://x.com/a?b=1&amp;c=2">https://x.com/a?b=1&amp;c=2</a>.</p>',
        )

    def test_html_list_escapes(self):
        from sre_work.richtext import html_list

        self.assertEqual(html_list(["a<b", "c"]), "<ul><li>a&lt;b</li><li>c</li></ul>")

    def test_to_text_strips_tags_and_entities(self):
        from sre_work.richtext import to_text

        html = "<p>A &amp; B</p><ul><li>x</li><li>y</li></ul><div>z<br/>w</div>"
        self.assertEqual(to_text(html), "A & B\n\n- x\n- y\n\nz\nw")

    def test_to_text_roundtrip_unicode(self):
        from sre_work.richtext import to_html, to_text

        text = to_text(to_html("Zażółć 🚀\n\n- x"))
        self.assertEqual(text, "Zażółć 🚀\n\n- x")


if __name__ == "__main__":
    unittest.main()
