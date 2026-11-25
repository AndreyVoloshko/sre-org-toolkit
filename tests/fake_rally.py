"""An in-memory Rally WSAPI v2.0 for tests.

Responses mirror the real JSON shapes (QueryResult / CreateResult / OperationResult with Errors and
Warnings, full-URL refs, collection stubs with Count, `_tagsNameArray`), honour `fetch`, apply
project scope, and evaluate the nested binary query syntax the adapter emits. Every request is
recorded in `requests` for assertions.
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from urllib.parse import parse_qs, unquote, urlparse

from sre_work.http import Response
from tests.helpers import RO_KEY, RW_KEY

BASE = "https://rally1.rallydev.com/slm/webservice/v2.0"
META = ("_ref", "_refObjectUUID", "_objectVersion", "_refObjectName", "_type")

TYPES = {
    # url key: (_type, ID prefix or None)
    "hierarchicalrequirement": ("HierarchicalRequirement", "US"),
    "defect": ("Defect", "DE"),
    "task": ("Task", "TA"),
    "portfolioitem/feature": ("PortfolioItem/Feature", "FEA"),
    "portfolioitem/teamfeature": ("PortfolioItem/TeamFeature", "TF"),
    "conversationpost": ("ConversationPost", None),
    "pullrequest": ("PullRequest", None),
    "iteration": ("Iteration", None),
    "tag": ("Tag", None),
    "project": ("Project", None),
    "workspace": ("Workspace", None),
    "user": ("User", None),
    "subscription": ("Subscription", None),
    "typedefinition": ("TypeDefinition", None),
    "attributedefinition": ("AttributeDefinition", None),
    "allowedattributevalue": ("AllowedAttributeValue", None),
}
COLLECTIONS = {"Tasks": "task", "Children": "hierarchicalrequirement", "Defects": "defect",
               "Discussion": "conversationpost", "Tags": "tag", "Workspaces": "workspace",
               "Attributes": "attributedefinition", "AllowedValues": "allowedattributevalue"}
REF_FIELDS = {"Owner", "Iteration", "Project", "Workspace", "Parent", "PortfolioItem", "WorkProduct",
              "Requirement", "Artifact", "User", "State", "TypeDef"}
TYPE_COLLECTIONS = {
    "hierarchicalrequirement": ["Tasks", "Children", "Defects", "Discussion", "Tags"],
    "defect": ["Tasks", "Discussion", "Tags"],
    "task": ["Discussion", "Tags"],
    "portfolioitem/feature": ["Children", "Discussion", "Tags"],
    "portfolioitem/teamfeature": ["Children", "Discussion", "Tags"],
    "typedefinition": ["Attributes"],
    "attributedefinition": ["AllowedValues"],
    "subscription": ["Workspaces"],
}


def short(ref: str) -> str:
    ref = ref or ""
    if "/webservice/v2.0" in ref:
        ref = ref.split("/webservice/v2.0", 1)[1]
    return "/" + ref.strip("/").lower() if ref else ""


class FakeRally:
    def __init__(self, ro_key: str = RO_KEY, rw_key: str = RW_KEY, today: str = "2026-11-25"):
        self.requests = []
        self.keys = {ro_key: (1, False), rw_key: (1, True)}
        self.objects: dict[str, dict] = {}  # short ref -> object (fields only, refs as short strings)
        self.collections: dict[str, list[str]] = {}  # short collection ref -> member refs
        self.next_oid = 5000
        self.counters = {"US": 1400, "DE": 500, "TA": 100}
        self.fail_next_post: str | None = None
        self.fail_on_post: dict[int, str] = {}  # 1-based POST number -> error message
        self.post_count = 0
        self.write_errors: dict[str, str] = {}  # url key -> error message for create
        self.seed(today)

    # ------------------------------------------------------------------ data
    def add(self, key: str, oid: int, **fields) -> str:
        ref = f"/{key}/{oid}"
        obj = {"ObjectID": oid, **fields}
        self.objects[ref] = obj
        return ref

    def seed(self, today: str) -> None:
        a = self.add
        a("user", 1, UserName="andrii@example.com", DisplayName="Andrii K", EmailAddress="andrii@example.com")
        a("user", 2, UserName="jane@example.com", DisplayName="Jane Doe", EmailAddress="jane@example.com")
        a("subscription", 50, Name="Sabre")
        a("workspace", 100, Name="Sabre Test", State="Open")
        self.collections["/subscription/50/workspaces"] = ["/workspace/100"]
        a("project", 200, Name="PNR SRE", State="Open", Workspace="/workspace/100")
        a("project", 201, Name="Other team", State="Open", Workspace="/workspace/100")
        for i, name in enumerate(["toil", "oncall", "incident-followup", "automation", "reliability", "request",
                                  "PNR Sync", "PNR Search", "Ticketing"]):
            a("tag", 300 + i, Name=name, Workspace="/workspace/100")
        a("iteration", 400, Name="Sprint 47", StartDate="2026-11-04T00:00:00.000Z",
          EndDate="2026-11-17T23:59:59.000Z", Project="/project/200", State="Accepted")
        a("iteration", 401, Name="Sprint 48", StartDate="2026-11-18T00:00:00.000Z",
          EndDate="2026-12-01T23:59:59.000Z", Project="/project/200", State="Committed")
        a("iteration", 402, Name="Sprint 49", StartDate="2026-12-02T00:00:00.000Z",
          EndDate="2026-12-15T23:59:59.000Z", Project="/project/200", State="Planning")
        a("portfolioitem/feature", 600, FormattedID="FEA7", Name="PNR platform reliability", Project="/project/200",
          State="/state/1")
        a("state", 1, Name="Developing")
        a("portfolioitem/teamfeature", 610, FormattedID="TF101", Name="Toil and manual operations",
          Project="/project/200", Parent="/portfolioitem/feature/600", State="/state/1")
        a("portfolioitem/teamfeature", 611, FormattedID="TF102", Name="Incident follow-ups",
          Project="/project/200", Parent="/portfolioitem/feature/600", State="/state/1")
        a("hierarchicalrequirement", 700, FormattedID="US1234", Name="Fix PNR sync retry", Owner="/user/1",
          ScheduleState="In-Progress", Blocked=False, BlockedReason="", Iteration="/iteration/401",
          Project="/project/200", PlanEstimate=3.0, PortfolioItem="/portfolioitem/teamfeature/611",
          Description="<p>Retries pile up when PNR ABC12D is locked.</p><ul><li>see runbook</li></ul>",
          LastUpdateDate="2026-11-24T16:00:00.000Z", Tags=["/tag/302"])
        a("hierarchicalrequirement", 701, FormattedID="US1190", Name="PNR sync lag alert", Owner="/user/1",
          ScheduleState="Defined", Blocked=False, BlockedReason="", Project="/project/200",
          Description="<p>Alert when the PNR sync queue lags.</p>", LastUpdateDate="2026-11-20T09:00:00.000Z",
          Tags=["/tag/306"])
        a("hierarchicalrequirement", 702, FormattedID="US1300", Name="Ticketing dashboard cleanup", Owner="/user/2",
          ScheduleState="Defined", Blocked=False, BlockedReason="", Iteration="/iteration/401",
          Project="/project/200", Description="", LastUpdateDate="2026-11-19T09:00:00.000Z", Tags=[])
        a("hierarchicalrequirement", 703, FormattedID="US1100", Name="Old done story", Owner="/user/1",
          ScheduleState="Accepted", Blocked=False, BlockedReason="", Iteration="/iteration/400",
          Project="/project/200", Description="", LastUpdateDate="2026-11-10T09:00:00.000Z", Tags=[])
        a("hierarchicalrequirement", 704, FormattedID="US1500", Name="Other team story", Owner="/user/2",
          ScheduleState="Defined", Blocked=False, BlockedReason="", Project="/project/201", Description="",
          LastUpdateDate="2026-11-19T09:00:00.000Z", Tags=[])
        a("defect", 800, FormattedID="DE456", Name="Search returns stale PNR status", Owner="/user/1",
          ScheduleState="In-Progress", State="Open", Blocked=True, BlockedReason="waiting on networking",
          Iteration="/iteration/401", Project="/project/200", Requirement="/hierarchicalrequirement/700",
          Description="", LastUpdateDate="2026-11-23T09:00:00.000Z", Tags=[], Severity="Minor Problem")
        a("task", 900, FormattedID="TA55", Name="Add retry metric", Owner="/user/1", State="Defined", Blocked=False,
          BlockedReason="", WorkProduct="/hierarchicalrequirement/700", Iteration="/iteration/401",
          Project="/project/200", LastUpdateDate="2026-11-24T10:00:00.000Z", Tags=[])
        self.collections["/hierarchicalrequirement/700/tasks"] = ["/task/900"]
        for i, (text, user, date) in enumerate([
            ("<p>Started on the retry logic.</p>", "/user/1", "2026-11-20T10:00:00.000Z"),
            ("<p>Mail j.doe@example.com for access.</p>", "/user/2", "2026-11-21T10:00:00.000Z"),
            ("<p>PR is up.</p>", "/user/1", "2026-11-22T10:00:00.000Z"),
            ("<p>Reviewed.</p>", "/user/2", "2026-11-23T10:00:00.000Z"),
        ]):
            a("conversationpost", 950 + i, Artifact="/hierarchicalrequirement/700", Text=text, User=user,
              CreationDate=date)
        self._seed_types()

    def _seed_types(self) -> None:
        defs = [
            (1, "HierarchicalRequirement", "Hierarchical Requirement", "HierarchicalRequirement", "US", None),
            (2, "Defect", "Defect", "Defect", "DE", None),
            (3, "Task", "Task", "Task", "TA", None),
            (4, "Feature", "Feature", "PortfolioItem/Feature", "FEA", 1),
            (5, "TeamFeature", "Team Feature", "PortfolioItem/TeamFeature", "TF", 0),
            (6, "ConversationPost", "Conversation Post", "ConversationPost", None, None),
            (7, "PullRequest", "Pull Request", "PullRequest", None, None),
            (8, "Iteration", "Iteration", "Iteration", None, None),
        ]
        states = ["Defined", "In-Progress", "Completed", "Accepted"]
        attrs = {
            "HierarchicalRequirement": [("Name", True, None), ("ScheduleState", True, states),
                                        ("Description", False, None), ("Owner", False, None)],
            "Defect": [("Name", True, None), ("ScheduleState", True, states),
                       ("State", True, ["Submitted", "Open", "Fixed", "Closed"]),
                       ("Severity", True, ["Crash/Data Loss", "Major Problem", "Minor Problem", "Cosmetic"])],
            "Task": [("Name", True, None), ("State", True, ["Defined", "In-Progress", "Completed"]),
                     ("WorkProduct", True, None)],
            "ConversationPost": [("Artifact", True, None), ("Text", True, None)],
            "PullRequest": [("Artifact", True, None), ("ExternalId", True, None), ("ExternalFormattedId", True, None),
                            ("Name", True, None), ("Url", True, None), ("Description", False, None)],
        }
        attr_oid = 2000
        for oid, element, name, type_path, prefix, ordinal in defs:
            fields = dict(ElementName=element, Name=name, TypePath=type_path, IDPrefix=prefix,
                          Ordinal=ordinal if ordinal is not None else -1)
            ref = self.add("typedefinition", oid, **fields)
            members = []
            for attr_name, required, allowed in attrs.get(element, []):
                attr_oid += 1
                aref = self.add("attributedefinition", attr_oid, ElementName=attr_name, Name=attr_name,
                                Required=required, Custom=False, Constrained=allowed is not None,
                                AttributeType="STRING" if allowed is None else "RATING")
                members.append(aref)
                values = []
                for v in allowed or []:
                    attr_oid += 1
                    values.append(self.add("allowedattributevalue", attr_oid, StringValue=v))
                self.collections[f"{aref}/allowedvalues"] = values
            self.collections[f"{ref}/attributes"] = members

    # ------------------------------------------------------------------ helpers
    def get(self, ref: str) -> dict:
        return self.objects[short(ref)]

    def find(self, formatted_id: str) -> tuple[str, dict]:
        for ref, obj in self.objects.items():
            if obj.get("FormattedID", "").upper() == formatted_id.upper():
                return ref, obj
        raise KeyError(formatted_id)

    def posts(self) -> list:
        return [r for r in self.requests if r.method == "POST"]

    @staticmethod
    def _type_of(ref: str) -> str:
        return ref.rsplit("/", 1)[0].lstrip("/")

    def _render(self, ref: str, fetch: set[str] | None, depth: int = 0) -> dict:
        obj = self.objects[ref]
        key = self._type_of(ref)
        out = {"_ref": BASE + ref, "_refObjectUUID": f"uuid-{obj['ObjectID']}", "_objectVersion": "1",
               "_refObjectName": obj.get("Name") or obj.get("DisplayName") or obj.get("StringValue") or "",
               "_type": TYPES.get(key, (key, None))[0]}
        if depth > 0:
            for f in ("FormattedID", "Name"):
                if fetch is not None and f in fetch and f in obj:
                    out[f] = obj[f]
            return out
        names = set(obj) | set(TYPE_COLLECTIONS.get(key, []))
        for f in names:
            if fetch is not None and f not in fetch:
                continue
            if f in COLLECTIONS:
                cref = self._collection_ref(ref, f)
                members = self._members(ref, f)
                coll = {"_ref": BASE + cref, "_type": TYPES[COLLECTIONS[f]][0], "Count": len(members)}
                if f == "Tags":
                    coll["_tagsNameArray"] = [{"Name": self.objects[m]["Name"], "_ref": BASE + m} for m in members]
                out[f] = coll
            elif f in REF_FIELDS and isinstance(obj.get(f), str) and obj[f].startswith("/"):
                out[f] = self._render(obj[f], fetch, depth + 1) if obj[f] in self.objects else None
            elif f in REF_FIELDS and obj.get(f) is None:
                out[f] = None
            else:
                out[f] = obj[f]
        return out

    def _collection_ref(self, ref: str, name: str) -> str:
        return f"{ref}/{name.lower()}"

    def _members(self, ref: str, name: str) -> list[str]:
        if name == "Tags":
            return list(self.objects[ref].get("Tags", []))
        if name == "Discussion":
            return [r for r, o in self.objects.items() if o.get("Artifact") == ref]
        return list(self.collections.get(self._collection_ref(ref, name), []))

    # ------------------------------------------------------------------ query language
    @staticmethod
    def parse(q: str):
        q = q.strip()
        if not (q.startswith("(") and q.endswith(")")):
            raise ValueError(f"bad query: {q}")
        inner = q[1:-1].strip()
        if inner.startswith("("):
            depth, in_quote = 0, False
            for i, ch in enumerate(inner):
                if ch == '"':
                    in_quote = not in_quote
                elif not in_quote and ch == "(":
                    depth += 1
                elif not in_quote and ch == ")":
                    depth -= 1
                    if depth == 0:
                        left, rest = inner[: i + 1], inner[i + 1:].strip()
                        op, right = rest.split(" ", 1)
                        if op not in ("AND", "OR"):
                            raise ValueError(f"bad operator {op} in {q}")
                        return (op, FakeRally.parse(left), FakeRally.parse(right))
            raise ValueError(f"unbalanced query: {q}")
        m = re.match(r'^([\w.]+)\s+(!=|<=|>=|=|<|>|!contains|contains)\s+(.+)$', inner)
        if not m:
            raise ValueError(f"bad clause: {inner}")
        value = m.group(3).strip()
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        return ("cmp", m.group(1), m.group(2), value)

    def _field(self, obj: dict, path: str):
        head, _, rest = path.partition(".")
        if head == "Tags":
            names = [self.objects[t]["Name"] for t in obj.get("Tags", [])]
            return names if rest == "Name" else obj.get("Tags", [])
        value = obj.get(head)
        if rest and isinstance(value, str) and value in self.objects:
            return self.objects[value].get(rest)
        return value

    def matches(self, obj: dict, node) -> bool:
        kind = node[0]
        if kind == "AND":
            return self.matches(obj, node[1]) and self.matches(obj, node[2])
        if kind == "OR":
            return self.matches(obj, node[1]) or self.matches(obj, node[2])
        _, field, op, value = node
        actual = self._field(obj, field)
        if value == "null":
            return (actual in (None, "")) if op == "=" else (actual not in (None, ""))
        if isinstance(actual, list):
            if op == "=":
                return value in actual
            if op == "!=":
                return value not in actual
            return any(value.lower() in str(a).lower() for a in actual) == (op == "contains")
        if isinstance(actual, bool):
            actual = "true" if actual else "false"
        if isinstance(actual, str) and actual.startswith("/") or value.startswith("/"):
            actual, value = short(str(actual or "")), short(value)
        a = "" if actual is None else str(actual)
        if field == "FormattedID":
            a, value = a.upper(), value.upper()
        if op == "=":
            return a == value
        if op == "!=":
            return a != value
        if op == "contains":
            return value.lower() in a.lower()
        if op == "!contains":
            return value.lower() not in a.lower()
        return {"<": a < value, "<=": a <= value, ">": a > value, ">=": a >= value}[op]

    # ------------------------------------------------------------------ transport
    def __call__(self, req) -> Response:
        self.requests.append(req)
        key = req.headers.get("ZSESSIONID")
        if key not in self.keys:
            return Response(401, {}, b"<html><body>Unauthorized</body></html>")
        user_oid, can_write = self.keys[key]
        url = urlparse(req.url)
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        if "/webservice/v2.0" not in url.path:
            return Response(404, {}, b"{}")
        path = unquote(url.path).split("/webservice/v2.0", 1)[1].strip("/")
        lower = path.lower()
        if req.method == "POST":
            return self._post(lower, json.loads(req.body.decode("utf-8")), can_write, params)
        if lower == "user" and not params.get("query"):
            return self._json({"User": self._render(f"/user/{user_oid}", self._fetch(params))})
        if lower == "subscription":
            obj = self._render("/subscription/50", None)
            obj["Workspaces"] = {"_ref": BASE + "/Subscription/50/Workspaces", "_type": "Workspace", "Count": 1}
            return self._query_result([obj])
        parts = lower.split("/")
        if len(parts) >= 3 and parts[-1] in {c.lower() for c in COLLECTIONS} and parts[-2].isdigit():
            owner_ref = "/" + "/".join(parts[:-1])
            name = next(c for c in COLLECTIONS if c.lower() == parts[-1])
            members = self._members(owner_ref, name) if owner_ref in self.objects else \
                self.collections.get(f"/{lower}", [])
            return self._page([self._render(m, self._fetch(params)) for m in members], params)
        if parts[-1].isdigit():
            ref = "/" + lower
            if ref not in self.objects:
                return Response(404, {}, b"{}")
            return self._json({TYPES[self._type_of(ref)][0].split("/")[-1]: self._render(ref, self._fetch(params))})
        if lower not in TYPES:
            return Response(404, {}, b'{"QueryResult": {"Errors": ["Not found"]}}')
        try:
            node = self.parse(params["query"]) if params.get("query") else None
        except ValueError as e:
            return self._query_result([], errors=[f"Could not parse: {e}"])
        refs = [r for r in self.objects if self._type_of(r) == lower]
        if lower not in ("user", "workspace", "subscription", "typedefinition", "attributedefinition", "tag",
                         "project", "allowedattributevalue"):
            refs = [r for r in refs if self._in_scope(self.objects[r], params)]
        found = [r for r in refs if node is None or self.matches(self.objects[r], node)]
        order = params.get("order", "")
        if order:
            field, _, direction = order.partition(" ")
            found.sort(key=lambda r: str(self.objects[r].get(field, "")), reverse=direction.upper() == "DESC")
        return self._page([self._render(r, self._fetch(params)) for r in found], params)

    def install(self):
        """Context manager: route every HttpClient through this fake."""
        from contextlib import contextmanager

        from sre_work import http

        @contextmanager
        def _cm():
            http.set_default_transport(self)
            try:
                yield self
            finally:
                http.set_default_transport(None)

        return _cm()

    def _in_scope(self, obj: dict, params: dict) -> bool:
        project = params.get("project")
        if not project:
            return True
        if short(project) == short(obj.get("Project", "")):
            return True
        return False

    @staticmethod
    def _fetch(params: dict) -> set[str] | None:
        f = params.get("fetch")
        if not f or f == "true":
            return None
        return set(f.split(","))

    def _page(self, results: list, params: dict) -> Response:
        start = int(params.get("start", "1"))
        size = int(params.get("pagesize", "20"))
        return self._query_result(results[start - 1: start - 1 + size], total=len(results), start=start, size=size)

    def _query_result(self, results, total=None, start=1, size=20, errors=None) -> Response:
        return self._json({"QueryResult": {"_rallyAPIMajor": "2", "_rallyAPIMinor": "0", "Errors": errors or [],
                                           "Warnings": [], "TotalResultCount": len(results) if total is None else total,
                                           "StartIndex": start, "PageSize": size, "Results": results}})

    @staticmethod
    def _json(data) -> Response:
        return Response(200, {"Content-Type": "application/json"}, json.dumps(data).encode())

    def _post(self, lower: str, body: dict, can_write: bool, params: dict) -> Response:
        create = lower.endswith("/create")
        wrapper = "CreateResult" if create else "OperationResult"
        if not can_write:
            return self._json({wrapper: {"_rallyAPIMajor": "2", "_rallyAPIMinor": "0",
                                         "Errors": ["Not authorized to perform action: Invalid key"], "Warnings": []}})
        self.post_count += 1
        if self.post_count in self.fail_on_post:
            return self._json({wrapper: {"Errors": [self.fail_on_post[self.post_count]], "Warnings": []}})
        if self.fail_next_post:
            msg, self.fail_next_post = self.fail_next_post, None
            return self._json({wrapper: {"Errors": [msg], "Warnings": []}})
        (type_name, fields), = body.items()
        clean = {}
        for k, v in fields.items():
            if isinstance(v, dict) and "_ref" in v:
                v = short(v["_ref"])
                if v not in self.objects:
                    return self._json({wrapper: {"Errors": [f"Could not read: invalid reference {v}"], "Warnings": []}})
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                v = [short(x["_ref"]) for x in v]
            clean[k] = v
        if create:
            key = lower[: -len("/create")]
            if key in self.write_errors:
                return self._json({wrapper: {"Errors": [self.write_errors[key]], "Warnings": []}})
            self.next_oid += 1
            prefix = TYPES[key][1]
            if prefix:
                self.counters[prefix] = self.counters.get(prefix, 0) + 1
                clean["FormattedID"] = f"{prefix}{self.counters[prefix]}"
            ref = self.add(key, self.next_oid, **clean)
        else:
            ref = "/" + lower
            if ref not in self.objects:
                return self._json({wrapper: {"Errors": ["Object not found"], "Warnings": []}})
            self.objects[ref].update(clean)
        return self._json({wrapper: {"_rallyAPIMajor": "2", "_rallyAPIMinor": "0", "Errors": [], "Warnings": [],
                                     "Object": self._render(ref, self._fetch(params))}})
