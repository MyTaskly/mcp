"""Tests for data formatters."""

from src.formatters import (
    format_categories_for_ui,
    format_date_for_mobile,
    format_notes_for_ui,
    format_tasks_for_ui,
    get_category_color,
    get_category_icon,
    get_priority_color,
    get_priority_emoji,
)


def test_format_date_for_mobile():
    """Test date formatting for mobile display."""
    # Test with valid ISO date
    date_str = "2025-12-15T18:00:00+00:00"
    result = format_date_for_mobile(date_str)
    assert result == "Lunedì 15 dicembre, 18:00"

    # Test with empty string and unparseable input
    assert format_date_for_mobile("") == ""
    assert format_date_for_mobile("not a date") == "not a date"


def test_get_priority_emoji():
    """Test priority marker mapping (plain text marker, no emoji)."""
    assert get_priority_emoji("Alta") == "[!]"
    assert get_priority_emoji("Media") == ""
    assert get_priority_emoji("Bassa") == ""


def test_get_priority_color():
    """Test priority color mapping."""
    assert get_priority_color("Alta") == "#EF4444"
    assert get_priority_color("Media") == "#F59E0B"
    assert get_priority_color("Bassa") == "#10B981"
    assert get_priority_color("Sconosciuta") == "#6B7280"


def test_get_category_color_and_icon():
    """Test category color/icon mapping."""
    # Test predefined categories
    assert get_category_color("Lavoro") == "#3B82F6"
    assert get_category_color("Personale") == "#8B5CF6"
    assert get_category_icon("Lavoro") == "briefcase"
    assert get_category_icon("") == "folder"

    # Test custom category (should hash to consistent color)
    color1 = get_category_color("CustomCategory")
    color2 = get_category_color("CustomCategory")
    assert color1 == color2  # Consistent hashing
    assert color1.startswith("#")


def test_format_tasks_for_ui():
    """Test complete task formatting for UI."""
    tasks = [
        {
            "task_id": 1,
            "title": "Test Task",
            "description": "Test description",
            "end_time": "2025-12-15T18:00:00+00:00",
            "start_time": None,
            "priority": "Alta",
            "status": "In sospeso",
            "category": "Lavoro"
        }
    ]

    result = format_tasks_for_ui(tasks)

    # Check structure
    assert result["type"] == "task_list"
    assert "tasks" in result
    assert "summary" in result
    assert "voice_summary" in result
    assert "columns" in result

    # Check task formatting
    task = result["tasks"][0]
    assert task["id"] == 1
    assert task["title"] == "Test Task"
    assert task["category"] == "Lavoro"
    assert task["endTimeFormatted"] == "Lunedì 15 dicembre, 18:00"

    # Check summary
    assert result["summary"]["total"] == 1
    assert result["summary"]["high_priority"] == 1
    assert result["summary"]["pending"] == 1

    # Check voice summary
    assert "1 task" in result["voice_summary"].lower()


def test_format_categories_and_notes_for_ui():
    categories = format_categories_for_ui(
        [{"category_id": 3, "name": "Lavoro", "description": "Ufficio"}], task_counts={3: 2}
    )
    assert categories["type"] == "category_list"
    assert categories["categories"][0]["taskCount"] == 2
    assert categories["summary"] == {"total": 1, "categories_with_tasks": 1, "total_tasks": 2}

    notes = format_notes_for_ui([{"note_id": 9, "title": "Latte", "color": "#4CAF50"}])
    assert notes["type"] == "note_list"
    assert notes["notes"][0]["id"] == 9
    assert "verdi" in notes["voice_summary"]
