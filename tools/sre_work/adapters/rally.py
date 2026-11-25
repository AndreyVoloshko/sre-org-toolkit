"""Rally WSAPI v2.0 adapter. Reads use the read-only key; writes (apply) use the full-access key.

Queries are scoped to the profile's workspace and project, always with an explicit fetch list,
and paginated with start/pagesize. Rally names (ScheduleState, PortfolioItem, …) live only here.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Callable

from .. import __version__
from .. import clock as clock_mod
from ..errors import ApiError, AuthError, SreError, ValidationError
from ..model import Change, Draft, Iteration, User, WorkItem, normalize_state
from ..richtext import html_list, to_html, to_text
from .base import SearchQuery

INTEGRATION_HEADERS = {
    "X-RallyIntegrationName": "sre-toolkit",
    "X-RallyIntegrationVendor": "PNR SRE",
    "X-RallyIntegrationVersion": __version__,
}
ITEM_FETCH = ["FormattedID", "Name", "ObjectID", "ScheduleState", "State", "Blocked", "BlockedReason", "Owner",
              "Iteration", "PlanEstimate", "Estimate", "Tags", "Parent", "PortfolioItem", "WorkProduct",
              "Requirement", "LastUpdateDate", "Project"]
DETAIL_FETCH = ITEM_FETCH + ["Description", "CreationDate", "Tasks", "Children", "Defects", "Discussion"]
USER_FETCH = "UserName,DisplayName,EmailAddress,ObjectID"
UI_KIND = {"hierarchicalrequirement": "userstory", "defect": "defect", "task": "task"}
PAGE = 200
DAY = 86400
MARKER = "Created with sre-toolkit"
STOPWORDS = frozenset("""a an the on in of for to and or with at by from is are be when above below over under into
    after before min mins ms sec secs s than not no fix add new via per""".split())


def _tokens(title: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", title.lower()) if t not in STOPWORDS and not t.isdigit()]


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _pr_parts(url: str) -> tuple[str, str]:
    """('sabre/pnr-sync#87', '#87') for a GitHub PR URL; falls back to the URL itself."""
    m = re.search(r"https?://[^/]+/([^/]+/[^/]+)/pull/(\d+)", url)
    if m:
        return f"{m.group(1)}#{m.group(2)}", f"#{m.group(2)}"
    return url, url


def _oid(ref: str) -> str:
    return ref.rstrip("/").rsplit("/", 1)[-1]


# --------------------------------------------------------------------------- query helpers


def _clean(value: str) -> str:
    return str(value).replace('"', "").replace("\\", "")


def q_eq(field: str, value: str, quote: bool = True) -> str:
    return f'({field} = "{_clean(value)}")' if quote else f"({field} = {value})"


def q_ne(field: str, value: str) -> str:
    return f'({field} != "{_clean(value)}")'


def q_contains(field: str, value: str) -> str:
    return f'({field} contains "{_clean(value)}")'


def _fold(op: str, clauses: tuple[str | None, ...]) -> str | None:
    parts = [c for c in clauses if c]
    if not parts:
        return None
    out = parts[0]
    for c in parts[1:]:
        out = f"({out} {op} {c})"
    return out


def q_and(*clauses: str | None) -> str | None:
    return _fold("AND", clauses)


def q_or(*clauses: str | None) -> str | None:
    return _fold("OR", clauses)


def short_ref(ref: str | None) -> str:
    """Full WSAPI URL → '/type/oid' (what queries and create bodies accept)."""
    if not ref:
        return ""
    if "/webservice/v2.0" in ref:
        ref = ref.split("/webservice/v2.0", 1)[1]
    return ref if ref.startswith("/") else "/" + ref


def _headers(key: str) -> dict[str, str]:
    return {"ZSESSIONID": key, **INTEGRATION_HEADERS}


def _check(result: dict | None, what: str = "Rally") -> None:
    if not isinstance(result, dict):
        raise ApiError(f"{what} returned an unexpected response")
    errors = result.get("Errors") or []
    if errors:
        msg = "; ".join(str(e) for e in errors)
        low = msg.lower()
        if "not authorized" in low or "invalid key" in low or "authenticat" in low:
            raise AuthError(f"Rally: {msg}",
                            hint="Writes need the full-access key (rally.rw); check keys with `sre auth status --check`.")
        raise ApiError(f"Rally: {msg}")


def _user_from(data: Any) -> User:
    u = None
    if isinstance(data, dict):
        u = data.get("User")
        if u is None and isinstance(data.get("QueryResult"), dict):
            results = data["QueryResult"].get("Results") or []
            u = results[0] if results else None
    if not isinstance(u, dict) or not u.get("_ref"):
        raise ApiError("Rally did not return the current user")
    return User(ref=short_ref(u["_ref"]), username=u.get("UserName", ""),
                display_name=u.get("DisplayName") or u.get("_refObjectName", ""), email=u.get("EmailAddress", ""))


def validate_key(profile, key: str, http) -> User:
    """Check an API key by asking Rally who owns it."""
    data = http.get_json(f"{profile.rally.base_url}/user", params={"fetch": USER_FETCH}, headers=_headers(key))
    return _user_from(data)


def _rally_time(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class RallyTracker:
    name = "rally"

    def __init__(self, profile, creds, http, cache=None, clock: Callable[[], datetime] | None = None):
        self.profile = profile
        self.creds = creds
        self.http = http
        self.cache = cache
        self.clock = clock or (lambda: clock_mod.now())
        self.base = profile.rally.base_url
        self._memo: dict[str, Any] = {}

    # ------------------------------------------------------------------ transport
    def _key(self, write: bool = False) -> str:
        if write:
            return self.creds.require("rally.rw", "write to Rally")
        return self.creds.require("rally.ro", "read from Rally")

    def _url(self, path: str) -> str:
        return path if path.startswith("https://") else self.base + path

    def _get(self, path: str, params: dict | None = None, write_key: bool = False) -> dict:
        return self.http.get_json(self._url(path), params=params, headers=_headers(self._key(write_key)))

    def _post(self, path: str, body: dict, params: dict | None = None) -> dict:
        return self.http.post_json(self._url(path), body, params=params, headers=_headers(self._key(write=True)))

    def _cached(self, key: str, ttl: float, compute: Callable[[], Any]) -> Any:
        if key in self._memo:
            return self._memo[key]
        value = self.cache.get(key, ttl) if self.cache else None
        if value is None:
            value = compute()
            if self.cache and value is not None:
                self.cache.put(key, value)
        self._memo[key] = value
        return value

    def _scope(self, scope: str) -> dict:
        if scope == "none":
            return {}
        params = {"workspace": self.workspace_ref()}
        if scope in ("project", "project-exact"):
            params["project"] = self.project_ref()
            down = self.profile.rally.project_scope_down and scope == "project"
            params["projectScopeDown"] = "true" if down else "false"
            params["projectScopeUp"] = "false"
        return params

    def _query(self, type_path: str, query: str | None, fetch: list[str], order: str | None = None,
               limit: int = PAGE, scope: str = "project") -> list[dict]:
        return self._paginate(f"/{type_path.lower()}", {**self._scope(scope), **({"query": query} if query else {})},
                              fetch, order, limit)

    def _collection(self, ref: str, fetch: list[str], limit: int = 500, order: str | None = None) -> list[dict]:
        return self._paginate(ref, {}, fetch, order, limit)

    def _paginate(self, path: str, base_params: dict, fetch: list[str], order: str | None, limit: int) -> list[dict]:
        results: list[dict] = []
        start = 1
        while len(results) < limit:
            params = {**base_params, "fetch": ",".join(fetch), "start": str(start),
                      "pagesize": str(min(PAGE, limit - len(results)))}
            if order:
                params["order"] = order
            data = self._get(path, params)
            qr = data.get("QueryResult") if isinstance(data, dict) else None
            _check(qr)
            page = qr.get("Results") or []
            results.extend(page)
            total = int(qr.get("TotalResultCount", len(results)))
            if not page or len(results) >= total:
                break
            start += len(page)
        return results[:limit]

    # ------------------------------------------------------------------ scope resolution
    def workspace_ref(self) -> str:
        ws = self.profile.rally.workspace.strip()
        if ws.isdigit():
            return f"/workspace/{ws}"
        if ws.lower().startswith("/workspace/"):
            return ws
        found = self._cached(f"rally:{self.base}:ws:{ws}", DAY, lambda: self._find_workspace(ws))
        return found["ref"]

    def workspace_info(self) -> dict:
        ws = self.profile.rally.workspace.strip()
        if ws.isdigit() or ws.lower().startswith("/workspace/"):
            ref = self.workspace_ref()
            data = self._get(ref, {"fetch": "Name,ObjectID"})
            obj = next(iter(data.values())) if isinstance(data, dict) and data else {}
            return {"name": obj.get("Name", ""), "ref": ref}
        return self._cached(f"rally:{self.base}:ws:{ws}", DAY, lambda: self._find_workspace(ws))

    def list_workspaces(self) -> list[dict]:
        data = self._get("/subscription", {"fetch": "Name,Workspaces"})
        qr = data.get("QueryResult") if isinstance(data, dict) else None
        if isinstance(qr, dict):
            _check(qr)
            sub = (qr.get("Results") or [{}])[0]
        else:
            sub = (data or {}).get("Subscription", {})
        coll = (sub or {}).get("Workspaces") or {}
        if not coll.get("_ref"):
            return []
        rows = self._collection(coll["_ref"], ["Name", "ObjectID", "State"])
        return [{"name": w.get("Name", ""), "ref": short_ref(w["_ref"]), "state": w.get("State", "")} for w in rows]

    def _find_workspace(self, name: str) -> dict:
        for w in self.list_workspaces():
            if w["name"] == name:
                return {"name": w["name"], "ref": w["ref"]}
        data = self._get("/workspace", {"query": q_eq("Name", name), "fetch": "Name,ObjectID"})
        qr = (data or {}).get("QueryResult") or {}
        hits = qr.get("Results") or []
        if len(hits) == 1:
            return {"name": hits[0].get("Name", name), "ref": short_ref(hits[0]["_ref"])}
        raise ValidationError(f"Rally workspace '{name}' was not found for your key",
                              hint="Check rally.workspace in the profile (exact name, or the ObjectID); "
                                   "`sre discover` lists the workspaces you can see.")

    def project_ref(self) -> str:
        return self.project_info()["ref"]

    def project_info(self) -> dict:
        pj = self.profile.rally.project.strip()
        if pj.isdigit() or pj.lower().startswith("/project/"):
            ref = pj if pj.startswith("/") else f"/project/{pj}"
            return {"name": pj, "ref": ref}
        ws = self.workspace_ref()
        return self._cached(f"rally:{self.base}:project:{ws}:{pj}", DAY, lambda: self._find_project(ws, pj))

    def _find_project(self, ws: str, name: str) -> dict:
        data = self._get("/project", {"workspace": ws, "query": q_eq("Name", name), "fetch": "Name,ObjectID,State",
                                      "pagesize": "20"})
        qr = (data or {}).get("QueryResult")
        _check(qr)
        hits = qr.get("Results") or []
        if not hits:
            raise ValidationError(f"Rally project '{name}' was not found in the workspace",
                                  hint="Check rally.project in the profile; `sre discover --projects` lists them.")
        if len(hits) > 1:
            raise ValidationError(f"several Rally projects are called '{name}'",
                                  details=[f"{h.get('Name')}: ObjectID {h.get('ObjectID')}" for h in hits],
                                  hint="Put the ObjectID in rally.project instead of the name.")
        return {"name": hits[0].get("Name", name), "ref": short_ref(hits[0]["_ref"])}

    def list_projects(self, limit: int = 200) -> list[dict]:
        rows = self._paginate("/project", {"workspace": self.workspace_ref()}, ["Name", "ObjectID", "State"],
                              "Name", limit)
        return [{"name": p.get("Name", ""), "ref": short_ref(p["_ref"]), "state": p.get("State", "")} for p in rows]

    def whoami(self, write_key: bool = False) -> User:
        key = self._key(write_key)
        digest = hashlib.sha256(key.encode()).hexdigest()[:16]

        def fetch() -> dict:
            data = self.http.get_json(f"{self.base}/user", params={"fetch": USER_FETCH}, headers=_headers(key))
            return _user_from(data).to_dict()

        return User(**self._cached(f"rally:{self.base}:user:{digest}", DAY, fetch))

    # ------------------------------------------------------------------ helpers
    def ui_url(self, type_path: str, oid: Any) -> str:
        low = type_path.lower()
        kind = UI_KIND.get(low, low)
        return f"{self.profile.rally.ui_base}/#/detail/{kind}/{oid}"

    def _states(self, item_type: str):
        return self.profile.states[item_type]

    def _open_clauses(self, item_type: str) -> list[str]:
        st = self._states(item_type)
        return [q_ne(st.field, d) for d in st.done]

    def _service_clause(self, service: str | None) -> str | None:
        if not service:
            return None
        r = self.profile.rally
        if r.service_mode == "tag":
            return q_eq("Tags.Name", r.service_tag_prefix + service)
        if r.service_mode == "field":
            return q_eq(r.service_field, service)
        return None

    @staticmethod
    def _name(obj: Any) -> str:
        return obj.get("_refObjectName", "") if isinstance(obj, dict) else ""

    def _to_item(self, obj: dict, type_path: str) -> WorkItem:
        item_type = self.profile.item_type_for(type_path)
        st = self.profile.states.get(item_type)
        state = obj.get(st.field) if st else None
        if not state:
            state = obj.get("ScheduleState") or obj.get("State") or ""
        if isinstance(state, dict):
            state = self._name(state)
        parent = obj.get("PortfolioItem") or obj.get("Parent") or obj.get("WorkProduct") or obj.get("Requirement")
        parent_id = ""
        if isinstance(parent, dict):
            parent_id = parent.get("FormattedID") or self._name(parent)
        tags = [t.get("Name", "") for t in (obj.get("Tags") or {}).get("_tagsNameArray", [])] \
            if isinstance(obj.get("Tags"), dict) else []
        estimate = obj.get("Estimate") if item_type == "task" else obj.get("PlanEstimate")
        return WorkItem(
            id=obj.get("FormattedID", ""), type=item_type, title=obj.get("Name", ""), state=str(state or ""),
            blocked=bool(obj.get("Blocked")), blocked_reason=obj.get("BlockedReason") or "",
            owner=self._name(obj.get("Owner")), iteration=self._name(obj.get("Iteration")),
            url=self.ui_url(type_path, obj.get("ObjectID", "")), ref=short_ref(obj.get("_ref")), tags=tags,
            estimate=estimate, parent=parent_id, updated=obj.get("LastUpdateDate", ""),
        )

    def lookup(self, item_id: str, fetch: list[str] | None = None) -> tuple[str, dict]:
        """(type path, raw object) for a FormattedID anywhere in the workspace."""
        return self._lookup(item_id, fetch or ["FormattedID", "Name", "ObjectID"])

    def _lookup(self, item_id: str, fetch: list[str]) -> tuple[str, dict]:
        item_id = item_id.strip().upper()
        type_path = self.profile.type_for_id(item_id)
        query = q_eq("FormattedID", item_id)
        hits = self._query(type_path, query, fetch, limit=1, scope="workspace")
        if not hits:
            raise ValidationError(f"{item_id} was not found in the Rally workspace",
                                  hint="Check the ID; `sre search --text …` finds items by title.")
        return type_path, hits[0]

    # ------------------------------------------------------------------ reads
    def search(self, q: SearchQuery) -> list[WorkItem]:
        text = (q.text or "").strip()
        types = [q.type] if q.type else ["story", "defect"]
        clauses: list[str | None] = []
        if re.fullmatch(r"[A-Za-z]+\d+", text):
            type_path = self.profile.type_for_id(text)
            types = [self.profile.item_type_for(type_path)]
            clauses.append(q_eq("FormattedID", text.upper()))
            include_done = True
        else:
            terms = [t for t in re.split(r"[^\w-]+", text) if len(t) >= 2][:6]
            clauses += [q_contains("Name", t) for t in terms]
            include_done = q.include_done
        clauses.append(self._service_clause(q.service))
        out: list[WorkItem] = []
        for item_type in types:
            if item_type not in self.profile.states:
                continue
            type_clauses = list(clauses)
            if q.state:
                try:
                    type_clauses.append(q_eq(self._states(item_type).field,
                                             normalize_state(q.state, item_type, self.profile)))
                except ValidationError:
                    continue
            elif not include_done:
                type_clauses += self._open_clauses(item_type)
            type_path = self.profile.type_path_for(item_type)
            rows = self._query(type_path, q_and(*type_clauses), ITEM_FETCH, order="LastUpdateDate DESC", limit=q.limit)
            out += [self._to_item(r, type_path) for r in rows]
        out.sort(key=lambda i: i.updated, reverse=True)
        return out[: q.limit]

    def get(self, item_id: str) -> WorkItem:
        type_path, obj = self._lookup(item_id, DETAIL_FETCH)
        item = self._to_item(obj, type_path)
        item.description = to_text(obj.get("Description") or "")
        children = []
        for coll, child_fetch, child_type in (
            ("Tasks", ["FormattedID", "Name", "State", "Owner", "Blocked"], "task"),
            ("Children", ["FormattedID", "Name", "ScheduleState", "Owner", "Blocked"], "story"),
            ("Defects", ["FormattedID", "Name", "ScheduleState", "Owner", "Blocked"], "defect"),
        ):
            stub = obj.get(coll)
            if isinstance(stub, dict) and stub.get("Count") and stub.get("_ref"):
                for c in self._collection(stub["_ref"], child_fetch, limit=50):
                    children.append({"id": c.get("FormattedID", ""), "type": child_type, "title": c.get("Name", ""),
                                     "state": c.get("State") or c.get("ScheduleState") or "",
                                     "owner": self._name(c.get("Owner")), "blocked": bool(c.get("Blocked"))})
        item.children = children
        posts = self._query("ConversationPost", q_eq("Artifact", short_ref(obj["_ref"]), quote=False),
                            ["Text", "User", "CreationDate"], order="CreationDate DESC", limit=3, scope="workspace")
        item.discussion = [{"author": self._name(p.get("User")), "date": p.get("CreationDate", ""),
                            "text": to_text(p.get("Text") or "")} for p in posts]
        return item

    def my_items(self, state: str | None = None, iteration: str | None = None) -> list[WorkItem]:
        me = self.whoami()
        it_ref = None
        if iteration and iteration != "any":
            it = self._find_iteration(iteration)
            if not it:
                return []
            it_ref = it["ref"]
        out: list[WorkItem] = []
        accepted_state = False
        for item_type in ("story", "defect", "task"):
            clauses: list[str | None] = [q_eq("Owner", me.ref, quote=False)]
            if state:
                try:
                    clauses.append(q_eq(self._states(item_type).field, normalize_state(state, item_type, self.profile)))
                    accepted_state = True
                except ValidationError:
                    continue
            else:
                clauses += self._open_clauses(item_type)
            if it_ref:
                clauses.append(q_eq("Iteration", it_ref, quote=False))
            type_path = self.profile.type_path_for(item_type)
            rows = self._query(type_path, q_and(*clauses), ITEM_FETCH, order="LastUpdateDate DESC", limit=100)
            out += [self._to_item(r, type_path) for r in rows]
        if state and not accepted_state:
            raise ValidationError(f"'{state}' is not a workflow state in the profile")
        return out

    def find_iteration(self, which: str = "current") -> dict | None:
        """{ref, name, start, end} of the current, next or previous iteration, or None."""
        return self._find_iteration(which)

    def _find_iteration(self, which: str) -> dict | None:
        now = _rally_time(self.clock())
        if which == "current":
            query, order = q_and(f'(StartDate <= "{now}")', f'(EndDate >= "{now}")'), "StartDate DESC"
        elif which == "next":
            query, order = f'(StartDate > "{now}")', "StartDate ASC"
        elif which == "previous":
            query, order = f'(EndDate < "{now}")', "EndDate DESC"
        else:
            raise ValidationError(f"iteration must be current, next or previous, not '{which}'")

        def fetch() -> dict | None:
            rows = self._query("Iteration", query, ["Name", "StartDate", "EndDate", "ObjectID", "State"],
                               order=order, limit=1, scope="project-exact")
            if not rows:
                return None
            r = rows[0]
            return {"ref": short_ref(r["_ref"]), "name": r.get("Name", ""), "start": r.get("StartDate", ""),
                    "end": r.get("EndDate", "")}

        day = self.clock().strftime("%Y-%m-%d")
        return self._cached(f"rally:{self.base}:iteration:{self.project_ref()}:{which}:{day}", 3600, fetch)

    def iteration(self, which: str = "current") -> Iteration | None:
        it = self._find_iteration(which)
        if not it:
            return None
        items: list[WorkItem] = []
        for item_type in ("story", "defect"):
            type_path = self.profile.type_path_for(item_type)
            rows = self._query(type_path, q_eq("Iteration", it["ref"], quote=False), ITEM_FETCH,
                               order="FormattedID", limit=500)
            items += [self._to_item(r, type_path) for r in rows]
        items.sort(key=lambda i: (i.type, i.id))
        return Iteration(ref=it["ref"], name=it["name"], start=it["start"], end=it["end"], items=items)

    # ------------------------------------------------------------------ schema and discovery
    def type_definitions(self) -> list[dict]:
        rows = self._query("TypeDefinition", None, ["ElementName", "Name", "TypePath", "IDPrefix", "Ordinal"],
                           limit=1000, scope="workspace")
        out = []
        for r in rows:
            if not r.get("IDPrefix"):
                continue
            tp = r.get("TypePath") or r.get("ElementName", "")
            out.append({"prefix": r["IDPrefix"], "type_path": tp, "name": r.get("Name", ""),
                        "ordinal": r.get("Ordinal"), "portfolio": tp.lower().startswith("portfolioitem/")})
        portfolio = [t for t in out if t["portfolio"] and isinstance(t["ordinal"], int) and t["ordinal"] >= 0]
        if portfolio:
            lowest = min(t["ordinal"] for t in portfolio)
            for t in portfolio:
                t["lowest_portfolio"] = t["ordinal"] == lowest
        return sorted(out, key=lambda t: (t["portfolio"], t.get("ordinal") or 0, t["prefix"]))

    def attributes(self, type_path: str, with_allowed: set[str] | None = None) -> dict[str, dict]:
        element = type_path.split("/")[-1]
        tds = self._query("TypeDefinition", q_eq("ElementName", element), ["ElementName", "TypePath", "Attributes"],
                          limit=10, scope="workspace")
        td = next((t for t in tds if (t.get("TypePath") or "").lower() == type_path.lower()), tds[0] if tds else None)
        if not td or not isinstance(td.get("Attributes"), dict):
            raise ApiError(f"Rally has no type definition for {type_path}")
        attrs = self._collection(td["Attributes"]["_ref"], ["ElementName", "Name", "AttributeType", "Required",
                                                             "ReadOnly", "Custom", "Constrained", "AllowedValues"])
        out: dict[str, dict] = {}
        for a in attrs:
            name = a.get("ElementName") or a.get("Name", "")
            allowed: list[str] = []
            stub = a.get("AllowedValues")
            wanted = with_allowed is None or name in with_allowed
            if wanted and a.get("Constrained") and isinstance(stub, dict) and stub.get("Count") and stub.get("_ref"):
                allowed = [v["StringValue"] for v in self._collection(stub["_ref"], ["StringValue"])
                           if v.get("StringValue")]
            out[name] = {"name": a.get("Name", name), "type": a.get("AttributeType", ""),
                         "required": bool(a.get("Required")), "read_only": bool(a.get("ReadOnly")),
                         "custom": bool(a.get("Custom")), "allowed": allowed}
        return out

    def tag_names(self, limit: int = 1000) -> list[str]:
        rows = self._query("Tag", None, ["Name"], order="Name", limit=limit, scope="workspace")
        return [r.get("Name", "") for r in rows]

    def discover(self) -> dict:
        types = self.type_definitions()
        states: dict[str, dict[str, list[str]]] = {}
        for tp in ("HierarchicalRequirement", "Defect", "Task"):
            attrs = self.attributes(tp, with_allowed={"ScheduleState", "State"})
            states[tp] = {f: attrs[f]["allowed"] for f in ("ScheduleState", "State") if f in attrs and attrs[f]["allowed"]}
        portfolio = []
        for t in types:
            if not t["portfolio"]:
                continue
            for r in self._query(t["type_path"], None, ["FormattedID", "Name", "State", "Parent"],
                                 order="FormattedID", limit=100):
                parent = r.get("Parent")
                portfolio.append({"id": r.get("FormattedID", ""), "name": r.get("Name", ""), "type_path": t["type_path"],
                                  "state": self._name(r.get("State")) or (r.get("State") or ""),
                                  "parent": parent.get("FormattedID", "") if isinstance(parent, dict) else "",
                                  "lowest_portfolio": bool(t.get("lowest_portfolio"))})
        current = self._find_iteration("current")
        return {
            "workspace": self.workspace_info(),
            "project": self.project_info(),
            "user": self.whoami().to_dict(),
            "types": types,
            "states": states,
            "tags": self.tag_names(),
            "portfolio": portfolio,
            "iteration": current["name"] if current else None,
        }

    # ------------------------------------------------------------------ planning (read-only key)
    def _find_user(self, who: str) -> User:
        query = q_or(q_eq("UserName", who), q_eq("EmailAddress", who))
        rows = self._paginate("/user", {"query": query}, USER_FETCH.split(","), None, 2)
        if len(rows) != 1:
            raise ValidationError(f"Rally user '{who}' was not found" if not rows else f"'{who}' matches several users",
                                  hint="Use the person's Rally username (usually their email).")
        return _user_from({"User": rows[0]})

    def _tag_refs(self, names: list[str]) -> list[str]:
        if not names:
            return []
        rows = self._query("Tag", q_or(*[q_eq("Name", n) for n in names]), ["Name", "ObjectID"], limit=200,
                           scope="workspace")
        by_name = {r.get("Name", "").lower(): short_ref(r["_ref"]) for r in rows}
        missing = [n for n in names if n.lower() not in by_name]
        if missing:
            raise ValidationError(f"tag(s) not found in Rally: {', '.join(missing)}",
                                  hint="Create them in Rally first — the toolkit never creates tags — "
                                       "or remove them from the profile.")
        return [by_name[n.lower()] for n in names]

    def _default_parent(self, draft: Draft) -> str | None:
        if draft.type != "story":
            return None
        for p in self.profile.real_parents():
            wanted = set(p.use_for)
            if "*" in wanted or wanted & set(draft.tags) or draft.service in wanted:
                return p.id
        return None

    def _parent_field(self, item_type: str, parent_type_path: str, parent_id: str) -> str:
        parent_kind = self.profile.item_type_for(parent_type_path)
        rules = {
            "story": {"portfolio": "PortfolioItem", "story": "Parent"},
            "task": {"story": "WorkProduct", "defect": "WorkProduct"},
            "defect": {"story": "Requirement"},
        }
        field = rules.get(item_type, {}).get(parent_kind)
        if not field:
            allowed = {"story": "a portfolio item (FEA/TF) or a story", "task": "a story or defect",
                       "defect": "a story"}[item_type]
            raise ValidationError(f"{parent_id} cannot be the parent of a {item_type}",
                                  hint=f"A {item_type}'s parent must be {allowed}.")
        return field

    def plan_create(self, draft: Draft) -> dict:
        type_path = self.profile.type_path_for(draft.type)
        res: dict[str, Any] = {"type_path": type_path, "workspace": self.workspace_ref(), "project": self.project_ref()}
        warnings: list[str] = []
        me = self.whoami()
        if draft.owner and draft.owner.lower() not in {me.username.lower(), me.email.lower()}:
            owner = self._find_user(draft.owner)
            res.update(owner_ref=owner.ref, owner_name=owner.display_name or owner.username)
        else:
            res.update(owner_ref=me.ref, owner_name=f"you ({me.display_name or me.username})")

        parent_id, origin = draft.parent, "draft"
        if not parent_id:
            parent_id, origin = self._default_parent(draft), "profile"
        if parent_id:
            p_type, p_obj = self._lookup(parent_id, ["FormattedID", "Name", "ObjectID"])
            res.update(parent=parent_id, parent_ref=short_ref(p_obj["_ref"]),
                       parent_field=self._parent_field(draft.type, p_type, parent_id),
                       parent_name=p_obj.get("Name", ""), parent_source=origin)

        if draft.iteration in ("current", "next"):
            it = self._find_iteration(draft.iteration)
            if it:
                res.update(iteration_ref=it["ref"], iteration_name=it["name"])
            else:
                warnings.append(f"no {draft.iteration} iteration in the project: the item stays unscheduled")
        else:
            res["iteration_name"] = "none (unscheduled)"

        tags = list(draft.tags)
        r = self.profile.rally
        if r.service_mode == "tag" and draft.service:
            tags.append(r.service_tag_prefix + draft.service)
        elif r.service_mode == "field" and draft.service:
            res.update(service_field=r.service_field, service_value=draft.service)
        res["tag_refs"] = self._tag_refs(list(dict.fromkeys(tags)))
        res["defaults"] = dict(r.defaults.get(draft.type, {}))
        return {"op": "create", "item": draft.to_dict(), "resolved": res, "warnings": warnings}

    def find_duplicates(self, draft: Draft) -> list[dict]:
        words = _tokens(draft.title)
        terms = sorted(dict.fromkeys(w for w in words if len(w) >= 3), key=len, reverse=True)[:3]
        by_terms = q_and(self._service_clause(draft.service), q_or(*[q_contains("Name", t) for t in terms]))
        by_incident = None
        if draft.source.kind == "incident" and draft.source.ref:
            by_incident = q_contains("Description", draft.source.ref)
        if not terms and not by_incident:
            return []
        found: dict[str, dict] = {}
        for item_type in ("story", "defect"):
            type_path = self.profile.type_path_for(item_type)
            for query, incident in ((by_terms if terms else None, False), (by_incident, True)):
                if not query:
                    continue
                full = q_and(query, *self._open_clauses(item_type))
                for row in self._query(type_path, full, ITEM_FETCH, limit=20):
                    item = self._to_item(row, type_path)
                    score = 1.0 if incident else round(_jaccard(set(words), set(_tokens(item.title))), 2)
                    if score >= 0.4 and score > found.get(item.id, {}).get("score", -1):
                        found[item.id] = {"id": item.id, "title": item.title, "state": item.state, "score": score}
        return sorted(found.values(), key=lambda d: (-d["score"], d["id"]))[:3]

    def plan_update(self, item_id: str, change: Change) -> dict:
        type_path, obj = self._lookup(item_id, ITEM_FETCH)
        item_type = self.profile.item_type_for(type_path)
        if item_type not in self.profile.states and (change.state or change.block_reason or change.unblock or change.pr_url):
            raise ValidationError(f"{item_id} is a {type_path}: only comments can be added to it")
        me = self.whoami()
        owner = obj.get("Owner")
        owner_ref = short_ref(owner.get("_ref")) if isinstance(owner, dict) else ""
        st = self.profile.states.get(item_type)
        before_state = (obj.get(st.field) if st else "") or ""
        before = {"state": before_state, "blocked": bool(obj.get("Blocked"))}
        warnings: list[str] = []
        change = Change(**change.to_dict())
        if change.state and change.state == before_state:
            warnings.append(f"{item_id} is already {before_state}")
            change.state = None
        if change.unblock and not before["blocked"]:
            warnings.append(f"{item_id} is not blocked")
            change.unblock = False
        if change.pr_url and not change.pr_title:
            change.pr_title = f"PR {_pr_parts(change.pr_url)[1]}"
        if change.is_empty():
            raise ValidationError(f"nothing to change: {'; '.join(warnings) or item_id}",
                                  hint="The item already looks like that in Rally.")
        return {"op": "update", "target": item_id.upper(), "target_ref": short_ref(obj["_ref"]), "type_path": type_path,
                "field": st.field if st else "", "title": obj.get("Name", ""), "owner_name": self._name(owner),
                "not_mine": bool(owner_ref) and owner_ref != me.ref, "before": before, "change": change.to_dict(),
                "warnings": warnings}

    # ------------------------------------------------------------------ writes (full-access key)
    def _write(self, path: str, body: dict, wrapper: str, fetch: str = "FormattedID,ObjectID,Name") -> dict:
        data = self._post(path, body, params={"fetch": fetch})
        result = data.get(wrapper) if isinstance(data, dict) else None
        _check(result)
        obj = result.get("Object")
        if not isinstance(obj, dict):
            raise ApiError(f"Rally did not return the written object ({path})")
        return obj

    def _description(self, item: Draft) -> str:
        parts = [to_html(item.context)] if item.context else []
        if item.done_criteria and not self.profile.rally.done_criteria_field:
            parts.append("<p><b>Done when</b></p>" + html_list(item.done_criteria))
        source = f"Source: {item.source.kind} {item.source.ref}" + (f" — {item.source.note}" if item.source.note else "")
        parts.append(to_html(source))
        parts.append(f"<p><i>{MARKER}</i></p>")
        return "".join(parts)

    def create(self, item: Draft, res: dict) -> dict:
        type_path = res["type_path"]
        fields: dict[str, Any] = {
            "Name": item.title,
            "Description": self._description(item),
            "Project": {"_ref": res["project"]},
            "Owner": {"_ref": res["owner_ref"]},
        }
        if res.get("iteration_ref"):
            fields["Iteration"] = {"_ref": res["iteration_ref"]}
        if res.get("parent_ref"):
            fields[res["parent_field"]] = {"_ref": res["parent_ref"]}
        if res.get("tag_refs"):
            fields["Tags"] = [{"_ref": r} for r in res["tag_refs"]]
        if item.estimate is not None:
            fields["Estimate" if item.type == "task" else "PlanEstimate"] = item.estimate
        if self.profile.rally.done_criteria_field and item.done_criteria:
            fields[self.profile.rally.done_criteria_field] = html_list(item.done_criteria)
        if res.get("service_field") and res.get("service_value"):
            fields[res["service_field"]] = res["service_value"]
        for k, v in (res.get("defaults") or {}).items():
            fields.setdefault(k, v)
        element = type_path.split("/")[-1]
        obj = self._write(f"/{type_path.lower()}/create", {element: fields}, "CreateResult")
        return {"id": obj.get("FormattedID", ""), "ref": short_ref(obj["_ref"]), "title": obj.get("Name", item.title),
                "url": self.ui_url(type_path, obj.get("ObjectID", _oid(obj["_ref"]))), "fields": sorted(fields)}

    def update(self, ref: str, type_path: str, fields: dict) -> dict:
        element = type_path.split("/")[-1]
        obj = self._write(ref, {element: fields}, "OperationResult")
        return {"ref": short_ref(obj["_ref"]), "fields": sorted(fields)}

    def comment(self, ref: str, text: str) -> dict:
        obj = self._write("/conversationpost/create",
                          {"ConversationPost": {"Artifact": {"_ref": ref}, "Text": to_html(text)}},
                          "CreateResult", fetch="ObjectID")
        return {"ref": short_ref(obj["_ref"]), "fields": ["Artifact", "Text"]}

    def link_pr(self, ref: str, url: str, title: str) -> dict:
        if self.profile.rally.pr_mode == "discussion":
            text = to_html(f"Pull request: {title}\n{url}")  # escapes the title, links the URL
            obj = self._write("/conversationpost/create", {"ConversationPost": {"Artifact": {"_ref": ref}, "Text": text}},
                              "CreateResult", fetch="ObjectID")
            return {"ref": short_ref(obj["_ref"]), "fields": ["Artifact", "Text"]}
        f = self.profile.rally.pr_fields
        external_id, formatted = _pr_parts(url)
        body = {f["artifact"]: {"_ref": ref}, f["url"]: url, f["name"]: title,
                f["external_id"]: external_id, f["external_formatted_id"]: formatted}
        obj = self._write("/pullrequest/create", {"PullRequest": body}, "CreateResult", fetch="ObjectID")
        return {"ref": short_ref(obj["_ref"]), "fields": sorted(body)}

    def apply(self, op: dict) -> dict:
        """Execute one planned operation. Returns {ok, id, url, actions, error}; never raises for API errors."""
        actions: list[dict] = []
        result: dict[str, Any] = {"ok": True, "op": op["op"], "actions": actions, "error": None}

        def run(action: str, fn: Callable[[], dict]) -> dict | None:
            try:
                out = fn()
                actions.append({"action": action, "ok": True, "fields": out.get("fields", [])})
                return out
            except SreError as e:
                actions.append({"action": action, "ok": False, "fields": [], "error": e.message})
                result.update(ok=False, error={"code": e.code, "message": e.message, "exit_code": e.exit_code,
                                               "hint": e.hint})
                return None

        if op["op"] == "create":
            item = Draft.from_dict(op["item"])
            out = run("create", lambda: self.create(item, op["resolved"]))
            if out:
                result.update(id=out["id"], ref=out["ref"], url=out["url"], title=out["title"])
            return result
        if op["op"] != "update":
            raise ValidationError(f"unknown operation {op['op']!r}")
        change = Change.from_dict(op["change"])
        ref, type_path = op["target_ref"], op["type_path"]
        result.update(id=op["target"], ref=ref, url=self.ui_url(type_path, _oid(ref)), title=op.get("title", ""))
        fields: dict[str, Any] = {}
        if change.state:
            fields[op["field"]] = change.state
        if change.block_reason:
            fields.update(Blocked=True, BlockedReason=change.block_reason)
        if change.unblock:
            fields.update(Blocked=False, BlockedReason="")
        steps: list[tuple[str, Callable[[], dict]]] = []
        if fields:
            steps.append(("update", lambda: self.update(ref, type_path, fields)))
        if change.comment:
            steps.append(("comment", lambda: self.comment(ref, change.comment or "")))
        if change.pr_url:
            steps.append(("link_pr", lambda: self.link_pr(ref, change.pr_url or "", change.pr_title or "Pull request")))
        for action, fn in steps:
            if run(action, fn) is None:
                break
        return result
