"""In-memory stand-in for the MyTaskly FastAPI backend, used through httpx.MockTransport.

It reproduces the parts of the real backend contract the MCP server depends on
(see mytaskly-server src/app/api/routes and src/app/schemas):

- every request needs ``X-API-Key`` and a user access token (HS256, ``type=access``,
  ``sub`` = user id) signed with the shared JWT secret;
- ``GET /tasks/`` takes no filters; ``GET /tasks/by-category-id/{id}`` filters by category;
- ``PUT /categories/{name}`` works by *name*, ``PUT /categories/id/{id}`` by id and
  replaces both name and description (name is required);
- ``PUT /notes/{id}`` only accepts title/color; the position has its own route;
- naive task datetimes are local time of the user (default Europe/Rome), stored in UTC.
"""

import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import httpx
import jwt

_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _error(status: int, detail: Any) -> httpx.Response:
    return httpx.Response(status, json={"detail": detail})


def _validation_error(field: str, msg: str) -> httpx.Response:
    return _error(422, [{"loc": ["body", field], "msg": msg, "type": "value_error"}])


class FakeBackend:
    def __init__(self, secret: str, api_key: str, user_timezone: str = "Europe/Rome"):
        self.secret = secret
        self.api_key = api_key
        self.user_timezone = user_timezone
        self.requests: List[Dict[str, Any]] = []
        self.categories: Dict[int, Dict[str, Any]] = {}
        self.tasks: Dict[int, Dict[str, Any]] = {}
        self.notes: Dict[int, Dict[str, Any]] = {}
        self._next_id = 100

    # ------------------------------------------------------------------ helpers
    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def add_category(self, user_id: int, name: str, description: Optional[str] = None) -> int:
        category_id = self._new_id()
        self.categories[category_id] = {
            "category_id": category_id,
            "name": name,
            "description": description,
            "user_id": user_id,
            "is_shared": False,
            "owner_id": user_id,
        }
        return category_id

    def add_task(
        self,
        user_id: int,
        category_id: int,
        title: str,
        end_time_utc: Optional[str] = None,
        status: str = "In sospeso",
        priority: str = "Bassa",
    ) -> int:
        task_id = self._new_id()
        self.tasks[task_id] = {
            "task_id": task_id,
            "user_id": user_id,
            "title": title,
            "description": "",
            "start_time": "2026-01-01T08:00:00+00:00",
            "end_time": end_time_utc,
            "duration_minutes": None,
            "priority": priority,
            "status": status,
            "category_id": category_id,
            # internal fields the MCP must not forward to the model
            "notification_sent": False,
            "google_calendar_event_id": None,
            "retry_count": 0,
        }
        return task_id

    def _to_utc(self, value: str) -> str:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo(self.user_timezone))
        return dt.astimezone(timezone.utc).isoformat()

    def calls(self, method: str, path_prefix: str = "") -> List[Dict[str, Any]]:
        return [
            r for r in self.requests if r["method"] == method and r["path"].startswith(path_prefix)
        ]

    # ------------------------------------------------------------------ transport
    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path
        self.requests.append({"method": request.method, "path": path, "json": body})

        if request.headers.get("X-API-Key") != self.api_key:
            return _error(403, "Invalid API key")

        auth = request.headers.get("Authorization", "")
        try:
            claims = jwt.decode(auth.removeprefix("Bearer "), self.secret, algorithms=["HS256"])
            if claims.get("type") != "access":
                raise ValueError("wrong token type")
            user_id = int(claims["sub"])
        except Exception as exc:  # noqa: BLE001 - mirror the backend's catch-all 401
            return _error(401, f"Invalid token: {exc}")

        method = request.method
        if path == "/auth/current_user_info" and method == "GET":
            return httpx.Response(200, json={"username": f"user{user_id}", "timezone": self.user_timezone})
        if path.startswith("/categories"):
            return self._categories(method, path, body, user_id)
        if path.startswith("/tasks"):
            return self._tasks(method, path, body, user_id)
        if path.startswith("/notes"):
            return self._notes(method, path, body, user_id)
        return _error(404, "Not Found")

    # ------------------------------------------------------------------ categories
    def _categories(self, method, path, body, user_id) -> httpx.Response:
        mine = [c for c in self.categories.values() if c["user_id"] == user_id]
        if path in ("/categories", "/categories/") and method == "GET":
            return httpx.Response(200, json=[{k: v for k, v in c.items()} for c in mine])
        if path == "/categories" and method == "POST":
            if not body or "name" not in body:
                return _validation_error("name", "Field required")
            category_id = self.add_category(user_id, body["name"], body.get("description"))
            return httpx.Response(200, json={"category_id": category_id, "status_code": 201})

        match = re.fullmatch(r"/categories/id/(\d+)", path)
        if match:
            category = self.categories.get(int(match.group(1)))
            if category is None or category["user_id"] != user_id:
                return _error(404, {"error": "Category not found"})
            if method == "PUT":
                if not body or "name" not in body:
                    return _validation_error("name", "Field required")
                category["name"] = body["name"]
                category["description"] = body.get("description")  # replaced, like the backend
                return httpx.Response(200, json={"message": "Category updated successfully"})
            if method == "DELETE":
                for task_id in [t for t, task in self.tasks.items() if task["category_id"] == category["category_id"]]:
                    del self.tasks[task_id]
                del self.categories[category["category_id"]]
                return httpx.Response(200, json={"message": "Category deleted successfully"})

        match = re.fullmatch(r"/categories/([^/]+)", path)
        if match and method == "PUT":
            # Name-based route: the id-as-name bug of the old client ends up here.
            name = match.group(1)
            if not any(c["name"] == name for c in mine):
                return _error(404, "Category not found")
            if not body or "name" not in body:
                return _validation_error("name", "Field required")
            return httpx.Response(200, json={"message": "Category updated successfully"})
        return _error(404, "Not Found")

    # ------------------------------------------------------------------ tasks
    def _tasks(self, method, path, body, user_id) -> httpx.Response:
        if path == "/tasks/" and method == "GET":
            return httpx.Response(200, json=[t for t in self.tasks.values() if t["user_id"] == user_id])
        if path == "/tasks" and method == "POST":
            for field in ("title", "description", "priority", "status", "user"):
                if field not in body:
                    return _validation_error(field, "Field required")
            category = self.categories.get(body.get("category_id"))
            if category is None:
                return _error(404, "Category not found")
            end_time = None
            if body.get("end_time"):
                try:
                    end_time = self._to_utc(body["end_time"])
                except ValueError:
                    return _validation_error("end_time", "Input should be a valid datetime")
            task_id = self.add_task(
                user_id, category["category_id"], body["title"], end_time,
                status=body["status"], priority=body["priority"],
            )
            self.tasks[task_id]["description"] = body["description"]
            return httpx.Response(200, json={"task_id": task_id, "status_code": 201})

        match = re.fullmatch(r"/tasks/by-category-id/(\d+)", path)
        if match and method == "GET":
            category_id = int(match.group(1))
            if category_id not in self.categories:
                return _error(404, "Category not found")
            return httpx.Response(200, json=[t for t in self.tasks.values() if t["category_id"] == category_id])

        match = re.fullmatch(r"/tasks/(\d+)", path)
        if match and method in ("PUT", "DELETE"):
            task = self.tasks.get(int(match.group(1)))
            if task is None or task["user_id"] != user_id:
                return _error(404, "Task not found or doesn't belong to the user")
            if method == "DELETE":
                del self.tasks[task["task_id"]]
                return httpx.Response(200, json={"message": "Task deleted successfully"})
            for field in ("title", "description", "duration_minutes", "priority", "status"):
                if body.get(field) is not None:
                    task[field] = body[field]
            if body.get("category_id") is not None:
                target = self.categories.get(body["category_id"])
                if target is None:
                    return _error(404, "Category not found")
                if target["user_id"] != user_id:
                    return _error(403, "No write access to the destination category")
                task["category_id"] = target["category_id"]
            if body.get("end_time"):
                task["end_time"] = self._to_utc(body["end_time"])
            return httpx.Response(200, json={"message": "Task updated successfully", "task_id": task["task_id"]})

        match = re.fullmatch(r"/tasks/([^/]+)", path)
        if match and method == "GET":
            # GET /tasks/{category_name}: e.g. the old "/tasks/statistics" call
            name = match.group(1)
            category = next((c for c in self.categories.values() if c["name"] == name), None)
            if category is None:
                return _error(404, "Category not found")
            return httpx.Response(200, json=[])
        return _error(404, "Not Found")

    # ------------------------------------------------------------------ notes
    def _notes(self, method, path, body, user_id) -> httpx.Response:
        if path == "/notes" and method == "GET":
            return httpx.Response(200, json=[n for n in self.notes.values() if n["user_id"] == user_id])
        if path == "/notes" and method == "POST":
            if not _HEX.match(body.get("color", "")):
                return _validation_error("color", "Color must be a valid hex color code")
            note_id = self._new_id()
            self.notes[note_id] = {
                "note_id": note_id,
                "user_id": user_id,
                "title": body["title"],
                "position_x": float(body["position_x"]),
                "position_y": float(body["position_y"]),
                "color": body["color"],
                "created_at": "2026-01-01T08:00:00+00:00",
            }
            return httpx.Response(200, json={"note_id": note_id, "status_code": 201})

        match = re.fullmatch(r"/notes/(\d+)(/position)?", path)
        if not match:
            return _error(404, "Not Found")
        note = self.notes.get(int(match.group(1)))
        if note is None or note["user_id"] != user_id:
            return _error(404, "Note not found or doesn't belong to the user")
        if match.group(2) and method == "PUT":
            for field in ("position_x", "position_y"):
                if field not in body:
                    return _validation_error(field, "Field required")
            note["position_x"] = float(body["position_x"])
            note["position_y"] = float(body["position_y"])
            return httpx.Response(200, json={"message": "Note position updated successfully"})
        if method == "PUT":
            # NoteUpdate only has title and color: other fields are silently ignored
            if body.get("color") is not None and not _HEX.match(body["color"]):
                return _validation_error("color", "Color must be a valid hex color code")
            for field in ("title", "color"):
                if body.get(field) is not None:
                    note[field] = body[field]
            return httpx.Response(200, json={"message": "Note updated successfully"})
        if method == "DELETE":
            del self.notes[note["note_id"]]
            return httpx.Response(200, json={"message": "Note deleted successfully"})
        return _error(404, "Not Found")
