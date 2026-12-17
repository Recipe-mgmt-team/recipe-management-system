"""Weekly meal planner and aggregated shopping list generator."""
from contextlib import closing
from typing import Optional

from app import pantry
from app.database import get_db
from app.nutrition import FIELDS

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MEAL_SLOTS = ("Breakfast", "Lunch", "Dinner", "Snack")
DAY_ORDER = {day: idx for idx, day in enumerate(DAYS)}
SLOT_ORDER = {slot: idx for idx, slot in enumerate(MEAL_SLOTS)}


def add_entry(day: str, meal_slot: str, recipe_id: int, servings: int = 1) -> Optional[dict]:
    """Add a recipe entry to the weekly meal plan."""
    with closing(get_db()) as conn, conn:
        recipe = conn.execute("SELECT id, title FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
        if not recipe:
            return None
        cur = conn.execute(
            "INSERT INTO meal_plan (day, meal_slot, recipe_id, servings) VALUES (?, ?, ?, ?)",
            (day, meal_slot, recipe_id, servings),
        )
        return {
            "id": cur.lastrowid,
            "day": day,
            "meal_slot": meal_slot,
            "recipe_id": recipe_id,
            "recipe_title": recipe["title"],
            "servings": servings,
        }


def delete_entry(entry_id: int) -> bool:
    """Remove a single entry from the weekly meal plan."""
    with closing(get_db()) as conn, conn:
        cur = conn.execute("DELETE FROM meal_plan WHERE id = ?", (entry_id,))
        return cur.rowcount > 0


def clear_plan() -> int:
    """Clear all entries from the weekly meal plan."""
    with closing(get_db()) as conn, conn:
        cur = conn.execute("DELETE FROM meal_plan")
        return cur.rowcount


def _empty_totals() -> dict:
    return {field: 0.0 for field in FIELDS}


def _round_totals(totals: dict) -> dict:
    return {field: round(value, 1) for field, value in totals.items()}


def get_plan() -> dict:
    """Return planned meals grouped by weekday along with daily and weekly nutrition totals."""
    with closing(get_db()) as conn:
        rows = conn.execute(
            """
            SELECT mp.id, mp.day, mp.meal_slot, mp.recipe_id, mp.servings, mp.created_at,
                   r.title AS recipe_title, r.category, r.prep_time_min,
                   n.calories, n.protein_g, n.carbs_g, n.fat_g, n.fiber_g
            FROM meal_plan mp
            JOIN recipes r ON r.id = mp.recipe_id
            LEFT JOIN nutrition n ON n.recipe_id = r.id
            """
        ).fetchall()

    sorted_rows = sorted(
        rows,
        key=lambda r: (DAY_ORDER.get(r["day"], 99), SLOT_ORDER.get(r["meal_slot"], 99), r["id"]),
    )

    entries = []
    days = {}
    daily_raw = {}
    weekly_raw = _empty_totals()

    for row in sorted_rows:
        planned_servings = row["servings"]
        scaled_nutrition = {}
        for field in FIELDS:
            val = row[field]
            scaled = round(val * planned_servings, 1) if val is not None else None
            scaled_nutrition[field] = scaled
            if scaled is not None:
                daily_raw.setdefault(row["day"], _empty_totals())[field] += val * planned_servings
                weekly_raw[field] += val * planned_servings

        entry = {
            "id": row["id"],
            "day": row["day"],
            "meal_slot": row["meal_slot"],
            "recipe_id": row["recipe_id"],
            "recipe_title": row["recipe_title"],
            "category": row["category"],
            "prep_time_min": row["prep_time_min"],
            "servings": planned_servings,
            "nutrition": scaled_nutrition,
            "created_at": row["created_at"],
        }
        entries.append(entry)
        days.setdefault(row["day"], {"entries": [], "daily_totals": _empty_totals()})
        days[row["day"]]["entries"].append(entry)

    for day, section in days.items():
        section["daily_totals"] = _round_totals(daily_raw.get(day, _empty_totals()))

    return {
        "total_meals": len(entries),
        "days": days,
        "entries": entries,
        "weekly_totals": _round_totals(weekly_raw),
    }


def generate_shopping_list(have_ingredients: list = None) -> dict:
    """Aggregate ingredients across planned meals, scaling by planned servings and excluding owned items."""
    have_keys = {pantry.ingredient_key(item) for item in (have_ingredients or []) if item and item.strip()} - {""}

    with closing(get_db()) as conn:
        planned_count = conn.execute("SELECT COUNT(*) FROM meal_plan").fetchone()[0]
        rows = conn.execute(
            """
            SELECT mp.servings AS planned_servings,
                   r.title AS recipe_title, r.servings AS recipe_servings,
                   i.name AS ingredient_name, i.amount, i.grams
            FROM meal_plan mp
            JOIN recipes r ON r.id = mp.recipe_id
            JOIN ingredients i ON i.recipe_id = r.id
            ORDER BY mp.id, i.position
            """
        ).fetchall()

    grouped = {}
    for row in rows:
        raw_name = (row["ingredient_name"] or "").strip()
        if not raw_name:
            continue
        key = pantry.ingredient_key(raw_name) or raw_name.casefold()
        scale = row["planned_servings"] / max(row["recipe_servings"] or 1, 1)
        scaled_grams = (row["grams"] or 0.0) * scale

        bucket = grouped.setdefault(
            key,
            {
                "ingredient": key,
                "display_name": raw_name,
                "grams_sum": 0.0,
                "has_grams": False,
                "amounts": [],
                "recipes": [],
            },
        )
        if scaled_grams > 0:
            bucket["grams_sum"] += scaled_grams
            bucket["has_grams"] = True
        raw_amount = (row["amount"] or "").strip()
        label = f"{raw_amount} ({row['recipe_title']})" if raw_amount else f"({row['recipe_title']})"
        if label not in bucket["amounts"]:
            bucket["amounts"].append(label)
        if row["recipe_title"] not in bucket["recipes"]:
            bucket["recipes"].append(row["recipe_title"])

    items = []
    excluded_have = []
    for key in sorted(grouped):
        bucket = grouped[key]
        entry = {
            "ingredient": bucket["ingredient"],
            "display_name": bucket["display_name"],
            "total_grams": round(bucket["grams_sum"], 1) if bucket["has_grams"] else None,
            "amounts": bucket["amounts"],
            "recipes": bucket["recipes"],
        }
        if key in have_keys:
            excluded_have.append(entry)
        else:
            items.append(entry)

    return {
        "total_planned_meals": planned_count,
        "total_items": len(items),
        "items": items,
        "excluded_have": excluded_have,
    }


def format_shopping_list_txt(shopping_list: dict) -> str:
    """Format a shopping list dictionary as a plain-text checklist."""
    lines = [
        f"NutriChef Shopping List ({shopping_list['total_planned_meals']} planned meals)",
        "=" * 48,
        "",
    ]
    if not shopping_list["items"]:
        lines.append("No items to buy.")
    else:
        for item in shopping_list["items"]:
            recipes_str = ", ".join(item["recipes"])
            if item["total_grams"] is not None:
                qty = f"{item['total_grams']} g"
            else:
                qty = "; ".join(item["amounts"])
            lines.append(f"[ ] {item['display_name']} - {qty} ({recipes_str})")

    if shopping_list["excluded_have"]:
        lines.extend(["", "Already at home (excluded):", "-" * 28])
        for item in shopping_list["excluded_have"]:
            lines.append(f"[x] {item['display_name']}")

    return "\n".join(lines) + "\n"
