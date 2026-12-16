"""MCP tools for task management."""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastmcp import Context
from src.auth import authenticate_from_context
from src.client import BackendError, category_client, task_client, user_client
from src.utils.dates import get_zone, local_today, parse_backend_datetime, to_local_iso

# Stati che non devono comparire tra i task scaduti / in arrivo
_CLOSED_STATUSES = {"Completato", "Annullato"}

# Campi del task restituiti al modello (il backend include anche campi interni:
# notifiche, sincronizzazione Google Calendar, user_id, ...)
_TASK_FIELDS = (
    "task_id",
    "title",
    "description",
    "status",
    "priority",
    "category_id",
    "end_time",
    "duration_minutes",
)


async def _user_zone(user_id: int) -> ZoneInfo:
    return get_zone(await user_client.get_timezone(user_id))


def _present_task(task: Dict[str, Any], zone: ZoneInfo) -> Dict[str, Any]:
    """Seleziona i campi utili al modello e converte end_time nel fuso dell'utente."""
    item = {field: task.get(field) for field in _TASK_FIELDS if field in task}
    if item.get("end_time"):
        item["end_time"] = to_local_iso(item["end_time"], zone)
    return item


async def get_tasks(
    ctx: Context,
    category_id: Optional[int] = None,
    priority: Optional[str] = None,
    status: Optional[str] = None,
    task_id: Optional[int] = None,
    title: Optional[str] = None
) -> Dict[str, Any]:
    """Recupera i task dell'utente come JSON grezzo per uso interno (lookup, validazione, filtri).

    Non mostra nulla all'utente. Restituisce dati strutturati per elaborazione interna.

    Parameters:
    - task_id: ID specifico del task (per cercare un singolo task)
    - title: Filtra per titolo con corrispondenza parziale case-insensitive — se più task corrispondono, li restituisce tutti
    - category_id: Filtra per ID categoria — se l'utente specifica il NOME, chiama prima get_my_categories() per ottenere l'ID
    - priority: Filtra per priorità — valori esatti: "Alta", "Media", "Bassa"
    - status: Filtra per stato — valori esatti: "In sospeso", "Completato", "Annullato"

    Ogni task contiene: task_id, title, description, status, priority, category_id,
    end_time (scadenza, ISO 8601 nel fuso orario dell'utente con offset esplicito) e duration_minutes.

    Quando usare:
    - Trovare task_id prima di modificare/completare/eliminare un task
    - Verificare se un task esiste
    - Filtrare task per elaborazione interna

    Attenzione nomi duplicati: se title restituisce più task, mostra i risultati all'utente e chiedi quale intende.

    Quando NON usare:
    - Se l'utente chiede "Mostrami i task" → usa show_tasks_to_user()

    Example:
        User: "Completa il task Riunione"
        → get_tasks(title="Riunione") per trovare task_id=12
        → complete_task(task_id=12)
    """
    user_id = authenticate_from_context(ctx)

    tasks, zone = await asyncio.gather(
        task_client.get_tasks(user_id, category_id, priority, status, task_id),
        _user_zone(user_id),
    )

    # Filter by title (partial, case-insensitive) client-side
    if title:
        title_lower = title.lower()
        tasks = [t for t in tasks if title_lower in (t.get("title") or "").lower()]

    items = [_present_task(task, zone) for task in tasks]
    return {
        "tasks": items,
        "total": len(items)
    }


async def update_task(
    ctx: Context,
    task_id: int,
    title: Optional[str] = None,
    description: Optional[str] = None,
    end_time: Optional[str] = None,
    duration_minutes: Optional[int] = None,
    priority: Optional[str] = None,
    status: Optional[str] = None,
    category_id: Optional[int] = None
) -> Dict[str, Any]:
    """Modifica un task esistente tramite il suo ID. Specifica solo i campi da aggiornare.

    Procedura obbligatoria: chiama sempre get_tasks() prima per ottenere il task_id corretto.
    Non indovinare l'ID.

    Parameters:
    - task_id: ID del task da modificare — ottienilo sempre con get_tasks() (obbligatorio)
    - title: Nuovo titolo (max 100 caratteri, opzionale)
    - description: Nuova descrizione con dettagli aggiuntivi (opzionale)
    - end_time: Scadenza in timezone locale dell'utente — formato "YYYY-MM-DD HH:MM:SS" (opzionale)
    - duration_minutes: Durata in minuti, range 1-10080 (opzionale)
    - priority: "Alta", "Media" o "Bassa" — solo valori italiani esatti (opzionale)
    - status: "In sospeso", "Completato" o "Annullato" — solo valori italiani esatti (opzionale)
    - category_id: Sposta il task in un'altra categoria — ottieni l'ID con get_my_categories() (opzionale)

    Example:
        User: "Sposta la riunione a domani"
        → get_tasks() → trova task_id=42 "Riunione team"
        → update_task(task_id=42, end_time="2026-03-20 10:00:00")
    """
    user_id = authenticate_from_context(ctx)

    changes = {
        "title": title,
        "description": description,
        "end_time": end_time,
        "duration_minutes": duration_minutes,
        "priority": priority,
        "status": status,
        "category_id": category_id,
    }
    updated_fields = [name for name, value in changes.items() if value is not None]
    if not updated_fields:
        return {
            "success": False,
            "task_id": task_id,
            "message": "Nessun campo da aggiornare: specifica almeno un campo da modificare."
        }
    if title is not None and len(title) > 100:
        return {
            "success": False,
            "task_id": task_id,
            "message": f"Title too long ({len(title)} chars). Max 100 chars. Move details to description."
        }

    await task_client.update_task(user_id=user_id, task_id=task_id, **changes)

    return {"success": True, "task_id": task_id, "updated_fields": updated_fields}


async def complete_task(ctx: Context, task_id: int) -> Dict[str, Any]:
    """Segna un task come completato. Shortcut rapido per update_task(status="Completato").

    Parameters:
    - task_id: ID del task da completare — ottienilo con get_tasks() se non lo conosci

    Quando usare:
    - L'utente dice "fatto", "completato", "ho finito [task]"

    Quando NON usare:
    - Per cambiare stato a "Annullato" → usa update_task(status="Annullato")
    """
    user_id = authenticate_from_context(ctx)

    await task_client.update_task(user_id=user_id, task_id=task_id, status="Completato")

    return {"success": True, "task_id": task_id}


async def delete_task(ctx: Context, task_id: int) -> Dict[str, Any]:
    """Elimina definitivamente un task tramite il suo ID. Operazione irreversibile.

    Procedura: ottieni il task_id con get_tasks() (non indovinarlo). Se più task corrispondono
    al nome indicato dall'utente, chiedi quale intende prima di eliminare.

    Parameters:
    - task_id: ID del task da eliminare — ottienilo con get_tasks() (obbligatorio)

    Quando NON usare:
    - Per annullare un task mantenendolo nello storico → usa update_task(status="Annullato")
    - Per segnarlo come fatto → usa complete_task()

    Example:
        User: "Elimina il task dentista"
        → get_tasks(title="dentista") → trova task_id=7
        → delete_task(task_id=7)
    """
    user_id = authenticate_from_context(ctx)

    await task_client.delete_task(user_id, task_id)

    return {"success": True, "task_id": task_id}


async def get_task_stats(ctx: Context) -> Dict[str, Any]:
    """Restituisce statistiche aggregate sui task dell'utente.

    Contiene: totale complessivo (total), conteggi per stato (by_status: In sospeso / Completato / Annullato),
    per priorità (by_priority: Alta / Media / Bassa), distribuzione per categoria
    (by_category: category_id, category_name, total, pending — ordinata dalla più numerosa),
    task in sospeso già scaduti (overdue) e percentuale di completamento (completion_rate_percent).

    Quando usare:
    - "Quanti task ho completato?", "Quanti task ad alta priorità ho?"
    - "Qual è la mia categoria con più task?", "Dammi un riepilogo della mia produttività"
    - "Quanti task ho in sospeso?"

    Quando NON usare:
    - Per vedere i task specifici → usa get_tasks() o show_tasks_to_user()
    """
    user_id = authenticate_from_context(ctx)

    tasks, categories = await asyncio.gather(
        task_client.get_tasks(user_id),
        category_client.get_categories(user_id),
    )
    category_names = {c.get("category_id"): c.get("name") for c in categories}
    now = datetime.now(timezone.utc)

    by_status = {"In sospeso": 0, "Completato": 0, "Annullato": 0}
    by_priority = {"Alta": 0, "Media": 0, "Bassa": 0}
    per_category: Dict[Any, Dict[str, Any]] = {}
    overdue = 0

    for task in tasks:
        status = task.get("status")
        priority = task.get("priority")
        by_status[status] = by_status.get(status, 0) + 1
        by_priority[priority] = by_priority.get(priority, 0) + 1

        category_id = task.get("category_id")
        entry = per_category.setdefault(category_id, {
            "category_id": category_id,
            "category_name": category_names.get(category_id) or "Senza categoria",
            "total": 0,
            "pending": 0,
        })
        entry["total"] += 1
        if status == "In sospeso":
            entry["pending"] += 1
            due = parse_backend_datetime(task.get("end_time"))
            if due is not None and due < now:
                overdue += 1

    total = len(tasks)
    by_category = sorted(per_category.values(), key=lambda e: (-e["total"], str(e["category_name"])))

    return {
        "success": True,
        "total": total,
        "by_status": by_status,
        "by_priority": by_priority,
        "by_category": by_category,
        "overdue": overdue,
        "completion_rate_percent": round(by_status["Completato"] * 100 / total, 1) if total else 0.0,
    }


async def get_overdue_tasks(ctx: Context) -> Dict[str, Any]:
    """Restituisce i task in sospeso con scadenza già passata, ordinati dal più vecchio al più recente.

    Ogni task nel risultato include il campo `days_overdue`: giorni di calendario (nel fuso orario
    dell'utente) trascorsi dalla scadenza — 0 se è scaduto oggi.
    I task senza data di scadenza, completati o annullati sono esclusi automaticamente.

    Quando usare:
    - "Quali task ho scaduto?", "Mostra i task in ritardo", "Quali impegni ho mancato?"
    - "Ho task arretrati?"
    """
    user_id = authenticate_from_context(ctx)

    all_tasks, zone = await asyncio.gather(task_client.get_tasks(user_id), _user_zone(user_id))
    now = datetime.now(timezone.utc)
    today = local_today(zone, now)

    overdue = []
    for task in all_tasks:
        if task.get("status") in _CLOSED_STATUSES:
            continue
        due = parse_backend_datetime(task.get("end_time"))
        if due is None or due >= now:
            continue
        item = _present_task(task, zone)
        item["days_overdue"] = (today - due.astimezone(zone).date()).days
        overdue.append((due, item))

    overdue.sort(key=lambda pair: pair[0])
    items = [item for _, item in overdue]
    return {"tasks": items, "total": len(items)}


async def get_upcoming_tasks(
    ctx: Context,
    days: Optional[int] = None,
    limit: Optional[int] = None
) -> Dict[str, Any]:
    """Restituisce i task in sospeso con scadenza futura, ordinati per data crescente.

    Parameters:
    - days: Finestra in giorni di calendario a partire da oggi (opzionale): 0 = solo oggi,
      1 = oggi e domani, 7 = fino a 7 giorni da oggi
    - limit: Numero massimo di task da restituire (opzionale)

    Ogni task nel risultato include il campo `days_until_due`: giorni di calendario (nel fuso orario
    dell'utente) alla scadenza — 0 = oggi, 1 = domani.
    I task senza data di scadenza, già scaduti, completati o annullati sono esclusi automaticamente.

    Combinazioni utili:
    - nessun parametro → tutti i task futuri
    - days=7 → task che scadono nei prossimi 7 giorni
    - limit=3 → i 3 task con scadenza più vicina in assoluto
    - days=7, limit=3 → i 3 task più vicini entro questa settimana

    Quando usare:
    - "Qual è il prossimo task?" → limit=1
    - "Cosa ho domani?" → days=1 e considera i task con days_until_due=1
    - "Cosa scade questa settimana?" → days=7
    - "Dammi le prossime 5 scadenze" → limit=5
    """
    user_id = authenticate_from_context(ctx)

    all_tasks, zone = await asyncio.gather(task_client.get_tasks(user_id), _user_zone(user_id))
    now = datetime.now(timezone.utc)
    today = local_today(zone, now)
    last_day = today + timedelta(days=max(days, 0)) if days is not None else None

    upcoming = []
    for task in all_tasks:
        if task.get("status") in _CLOSED_STATUSES:
            continue
        due = parse_backend_datetime(task.get("end_time"))
        if due is None or due <= now:
            continue
        due_day = due.astimezone(zone).date()
        if last_day is not None and due_day > last_day:
            continue
        item = _present_task(task, zone)
        item["days_until_due"] = (due_day - today).days
        upcoming.append((due, item))

    upcoming.sort(key=lambda pair: pair[0])
    items: List[Dict[str, Any]] = [item for _, item in upcoming]
    if limit is not None:
        items = items[:max(limit, 0)]

    return {
        "success": True,
        "tasks": items,
        "total": len(items)
    }


async def add_task(
    ctx: Context,
    title: str,
    category_name: str = "Generale",
    end_time: Optional[str] = None,
    duration_minutes: Optional[int] = None,
    description: Optional[str] = None,
    priority: str = "Bassa"
) -> Dict[str, Any]:
    """Crea un nuovo task. La categoria deve esistere — restituisce errore con suggerimenti se non trovata.

    Parameters:
    - title: Titolo breve e identificativo (obbligatorio, max 100 caratteri)
      Buono: "Riunione Vicenza" | Cattivo: "Riunione di lavoro importante a Vicenza il pomeriggio"
    - category_name: Nome categoria esistente (default: "Generale") — non crea categorie automaticamente
    - end_time: Scadenza in timezone locale — formato "YYYY-MM-DD HH:MM:SS", includi ora appropriata al contesto
    - duration_minutes: Durata prevista in minuti, range 1-10080 (opzionale)
    - description: Tutti i dettagli, contesto e note aggiuntive (opzionale)
    - priority: "Alta", "Media" o "Bassa" — deduci dal contesto (default: "Bassa")

    Regola titolo/descrizione: il titolo identifica, la descrizione spiega.
    Metti SEMPRE i dettagli nella descrizione, non nel titolo.

    Flusso se categoria non trovata: il tool restituisce `"success": false` con `category_suggestions`.
    In quel caso mostra i suggerimenti all'utente e chiedi se vuole creare la categoria o usarne una esistente.
    Se conferma la creazione → chiama create_category() → poi richiama add_task().

    Examples:
    - add_task(title="Riunione team", end_time="2026-03-20 10:00:00", description="Meeting settimanale")
    - add_task(title="Palestra", category_name="Sport", end_time="2026-03-20 18:00:00", duration_minutes=60)
    """
    user_id = authenticate_from_context(ctx)

    title = (title or "").strip()
    if not title:
        return {"success": False, "message": "Title is required."}

    # Validate title length
    if len(title) > 100:
        return {
            "success": False,
            "message": f"Title too long ({len(title)} chars). Max 100 chars. Move details to description.",
            "title_length": len(title),
            "max_length": 100
        }

    try:
        # Get all categories to find the category_id
        categories = await category_client.get_categories(user_id)

        # Find category by name (case-insensitive)
        category_id = None
        category_used = (category_name or "Generale").strip()

        for cat in categories:
            if (cat.get("name") or "").lower() == category_used.lower():
                category_id = cat["category_id"]
                category_used = cat["name"]  # Use exact name from database
                break

        if category_id is None:
            # Category not found, return error with suggestions
            category_names = [cat["name"] for cat in categories[:5]]
            return {
                "success": False,
                "message": f"Category '{category_used}' not found. Existing categories: {', '.join(category_names)}",
                "category_suggestions": category_names,
                "action_required": "ask_user_to_create_category"
            }

        # Create task via FastAPI with category_id
        result = await task_client.create_task(
            user_id=user_id,
            title=title,
            category_id=category_id,
            end_time=end_time,
            duration_minutes=duration_minutes,
            description=description,
            priority=priority or "Bassa"
        )

        return {
            "success": True,
            "task_id": (result or {}).get("task_id"),
            "category_used": category_used
        }
    except BackendError as e:
        return {
            "success": False,
            "message": f"Failed to create task: {e}",
            "error": str(e)
        }


async def show_tasks_to_user(
    ctx: Context,
    category_id: Optional[int] = None,
    priority: Optional[str] = None,
    status: Optional[str] = None,
    due_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None
) -> Dict[str, Any]:
    """Mostra i task all'utente nell'app mobile. L'app legge il type e renderizza la lista autonomamente.

    Parameters:
    - category_id: Filtra per ID categoria (opzionale)
    - priority: "Alta", "Media" o "Bassa" (opzionale)
    - status: "In sospeso", "Completato" o "Annullato" (opzionale)
    - due_date: Data specifica formato "YYYY-MM-DD" (opzionale, alternativo a start/end_date)
    - start_date: Inizio range date formato "YYYY-MM-DD" (opzionale)
    - end_date: Fine range date formato "YYYY-MM-DD" (opzionale)

    I filtri sono combinabili. Usa due_date per un giorno preciso, start_date/end_date per un intervallo.

    Quando usare:
    - "Mostrami i task", "Quali task ho?", "Fammi vedere i miei impegni"
    - "Mostra i task ad alta priorità di questa settimana"
    - "Task che scadono il 15 marzo"

    Quando NON usare:
    - Per lookup interni o trovare un task_id → usa get_tasks()
    """
    authenticate_from_context(ctx)

    filters_applied = {}
    if category_id:
        filters_applied["category_id"] = category_id
    if priority:
        filters_applied["priority"] = priority
    if status:
        filters_applied["status"] = status
    if due_date:
        filters_applied["due_date"] = due_date
    if start_date or end_date:
        filters_applied["date_range"] = f"{start_date or 'start'} to {end_date or 'end'}"

    return {
        "type": "task_list",
        "success": True,
        **({"filters_applied": filters_applied} if filters_applied else {})
    }
