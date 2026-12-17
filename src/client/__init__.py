"""HTTP clients for MyTaskly FastAPI server."""

from .base import BackendError
from .categories import category_client
from .tasks import task_client
from .notes import note_client
from .health import health_client
from .users import user_client

__all__ = [
    "BackendError",
    "category_client",
    "task_client",
    "note_client",
    "health_client",
    "user_client",
]
