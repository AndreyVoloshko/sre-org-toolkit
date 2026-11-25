"""ServiceNow Table API, read-only: GET on incident/problem/change_request. No write path exists."""

from __future__ import annotations

import base64
import re
from datetime import datetime, timezone

from ..errors import ValidationError

TABLES = {"INC": "incident", "PRB": "problem", "CHG": "change_request"}
FIELDS = ["number", "short_description", "description", "priority", "state", "cmdb_ci", "assignment_group",
          "assigned_to", "opened_at", "resolved_at", "close_notes", "sys_id", "sys_updated_on"]
_NUMBER = re.compile(r"^([A-Z]+)(\d{5,})$")


class ServiceNow:
    def __init__(self, profile, creds, http):
        self.profile = profile
        self.settings = profile.servicenow
        self.creds = creds
        self.http = http

    def _headers(self) -> dict[str, str]:
        if self.settings.auth == "apikey":
            return {"x-sn-apikey": self.creds.require("snow.apikey", "read ServiceNow")}
        user = self.creds.require("snow.user", "read ServiceNow")
        password = self.creds.require("snow.password", "read ServiceNow")
        token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
        return {"Authorization": f"Basic {token}"}

    def _table(self, table: str, query: str, limit: int) -> list[dict]:
        headers = self._headers()
        params = {"sysparm_query": query, "sysparm_fields": ",".join(FIELDS), "sysparm_limit": str(limit),
                  "sysparm_display_value": "true", "sysparm_exclude_reference_link": "true"}
        data = self.http.get_json(f"{self.settings.instance}/api/now/table/{table}", params=params, headers=headers)
        rows = data.get("result") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise ValidationError("ServiceNow returned an unexpected response")
        return rows

    def _shape(self, row: dict, table: str) -> dict:
        def val(key: str) -> str:
            v = row.get(key, "")
            return v.get("display_value", "") if isinstance(v, dict) else str(v or "")

        return {
            "number": val("number"), "table": table, "short_description": val("short_description"),
            "description": val("description"), "priority": val("priority"), "state": val("state"),
            "ci": val("cmdb_ci"), "group": val("assignment_group"), "assigned_to": val("assigned_to"),
            "opened_at": val("opened_at"), "resolved_at": val("resolved_at"), "close_notes": val("close_notes"),
            "updated": val("sys_updated_on"),
            "url": f"{self.settings.instance}/{table}.do?sys_id={val('sys_id')}",
        }

    def get(self, number: str) -> dict:
        number = number.strip().upper()
        m = _NUMBER.match(number)
        if not m or m.group(1) not in TABLES:
            raise ValidationError(f"'{number}' is not an incident, problem or change number",
                                  hint="Use INC…, PRB… or CHG… followed by digits.")
        table = TABLES[m.group(1)]
        rows = self._table(table, f"number={number}", 1)
        if not rows:
            raise ValidationError(f"{number} was not found in ServiceNow")
        return self._shape(rows[0], table)

    def mine(self, since: datetime) -> list[dict]:
        group = self.settings.assignment_group.replace("^", "")
        stamp = since.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        query = f"assignment_group.name={group}^sys_updated_on>={stamp}^ORDERBYDESCsys_updated_on"
        return [self._shape(r, "incident") for r in self._table("incident", query, 100)]

    def ping(self) -> None:
        self._table("incident", "ORDERBYDESCsys_updated_on", 1)
