"""MCP meta-tools for advanced operations."""

from typing import Any, Dict, List, Optional

from fastmcp import Context
from pydantic import BaseModel, Field

from src.auth import authenticate_from_context
from src.client import BackendError, category_client, task_client


class TaskItem(BaseModel):
    """Un task da creare con add_multiple_tasks."""

    title: str = Field(description="Titolo breve (obbligatorio, max 100 caratteri)")
    category_name: str = Field(default="Generale", description="Nome categoria (default: \"Generale\")")
    end_time: Optional[str] = Field(
        default=None, description="Scadenza in timezone locale, formato \"YYYY-MM-DD HH:MM:SS\""
    )
    duration_minutes: Optional[int] = Field(default=None, description="Durata in minuti, 1-10080")
    description: Optional[str] = Field(default=None, description="Dettagli aggiuntivi")
    priority: str = Field(default="Bassa", description="\"Alta\", \"Media\" o \"Bassa\"")


async def add_multiple_tasks(
    ctx: Context,
    tasks: List[TaskItem],
    auto_create_categories: bool = False
) -> Dict[str, Any]:
    """Crea più task in una sola chiamata. Più efficiente di chiamare add_task() ripetutamente.

    Parameters:
    - tasks: Lista di task da creare. Ogni task è un oggetto con:
      - title: Titolo (obbligatorio, max 100 caratteri)
      - category_name: Nome categoria (opzionale, default: "Generale")
      - end_time: Scadenza in timezone locale, formato "YYYY-MM-DD HH:MM:SS" (opzionale)
      - duration_minutes: Durata in minuti, range 1-10080 (opzionale)
      - description: Dettagli aggiuntivi (opzionale)
      - priority: "Alta", "Media" o "Bassa" (opzionale, default: "Bassa")
    - auto_create_categories: Se True, crea le categorie mancanti automaticamente (default: False).
      Se False, i task con categoria inesistente falliscono con un errore esplicito.

    Restituisce created_tasks (task_id, title, category_used), failed_tasks (index, title, error)
    e un summary con i conteggi. I task vengono creati in ordine; un errore su un task non blocca gli altri.

    Quando usare:
    - L'utente elenca più task contemporaneamente: "Aggiungi: Spesa, Dentista, Palestra"
    - Bulk import da liste o note
    """
    user_id = authenticate_from_context(ctx)

    created_tasks: List[Dict[str, Any]] = []
    failed_tasks: List[Dict[str, Any]] = []
    categories_created: List[str] = []
    categories_used: List[str] = []

    # One category lookup for the whole batch: lower-case name -> (id, exact name)
    categories = await category_client.get_categories(user_id)
    category_ids = {
        (c.get("name") or "").lower(): (c["category_id"], c.get("name"))
        for c in categories
    }

    for index, item in enumerate(tasks):
        title = (item.title or "").strip()
        if not title:
            failed_tasks.append({"index": index, "title": item.title, "error": "Missing required field: title"})
            continue
        if len(title) > 100:
            failed_tasks.append({
                "index": index,
                "title": title,
                "error": f"Title too long ({len(title)} chars). Max 100 chars. Move details to description.",
            })
            continue

        category_name = (item.category_name or "Generale").strip()
        try:
            found = category_ids.get(category_name.lower())
            if found is None:
                if not auto_create_categories:
                    failed_tasks.append({
                        "index": index,
                        "title": title,
                        "error": f"Category '{category_name}' not found",
                    })
                    continue
                created = await category_client.create_category(
                    user_id, category_name, "Categoria creata automaticamente"
                )
                found = (created["category_id"], category_name)
                category_ids[category_name.lower()] = found
                categories_created.append(category_name)

            category_id, exact_name = found
            result = await task_client.create_task(
                user_id=user_id,
                title=title,
                category_id=category_id,
                end_time=item.end_time,
                duration_minutes=item.duration_minutes,
                description=item.description,
                priority=item.priority or "Bassa",
            )
            created_tasks.append({
                "task_id": (result or {}).get("task_id"),
                "title": title,
                "category_used": exact_name,
            })
            if exact_name not in categories_used:
                categories_used.append(exact_name)
        except BackendError as exc:
            failed_tasks.append({"index": index, "title": title, "error": str(exc)})

    return {
        # True if at least one task was created: do not retry the whole batch
        # (it would duplicate the created ones), only the failed_tasks.
        "success": len(created_tasks) > 0,
        "created_tasks": created_tasks,
        "failed_tasks": failed_tasks,
        "categories_created": categories_created,
        "categories_used": categories_used,
        "summary": {
            "total_tasks_requested": len(tasks),
            "tasks_created": len(created_tasks),
            "tasks_failed": len(failed_tasks),
            "categories_created": len(categories_created),
            "categories_used": len(categories_used)
        },
        "message": f"Created {len(created_tasks)}/{len(tasks)} tasks successfully"
    }
