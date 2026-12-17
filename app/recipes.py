"""Recipe create / read / search / delete. Kept free of web-framework code."""
import json
from collections import defaultdict
from contextlib import closing

from app import pantry
from app.food_images import representative_image
from app.database import get_db
from app.nutrition import FIELDS, calculate, coverage_status

SUMMARY_SQL = """
SELECT r.id, r.title, r.description, r.prep_time_min, r.servings, r.servings_estimated, r.category, r.meal_type,
       r.cuisine, r.image_url, r.source, r.created_at,
       n.calories, n.protein_g, n.carbs_g, n.fat_g, n.fiber_g, n.matched_count, n.total_count,
       (SELECT COUNT(*) FROM ingredients i WHERE i.recipe_id=r.id) AS ingredient_count,
       (SELECT json_group_array(i.name) FROM ingredients i WHERE i.recipe_id=r.id) AS ingredient_names
FROM recipes r LEFT JOIN nutrition n ON n.recipe_id = r.id
"""

SORT_CLAUSES = {
    "newest": "r.id DESC",
    "calories_asc": "CASE WHEN n.calories IS NULL THEN 1 ELSE 0 END, n.calories ASC, r.id DESC",
    "calories_desc": "CASE WHEN n.calories IS NULL THEN 1 ELSE 0 END, n.calories DESC, r.id DESC",
    "protein_desc": "CASE WHEN n.protein_g IS NULL THEN 1 ELSE 0 END, n.protein_g DESC, r.id DESC",
    "prep_time_asc": "CASE WHEN r.prep_time_min IS NULL THEN 1 ELSE 0 END, r.prep_time_min ASC, r.id DESC",
}


def _summary(row) -> dict:
    d = dict(row)
    d["representative_image"] = representative_image(json.loads(d.pop("ingredient_names")))
    d["nutrition"] = {f: d.pop(f) for f in FIELDS}
    d["nutrition"]["matched_count"] = d.pop("matched_count")
    d["nutrition"]["total_count"] = d.pop("total_count")
    n = d["nutrition"]
    n["ingredient_count"] = d.pop("ingredient_count")
    n["status"] = coverage_status(n["matched_count"], n["ingredient_count"])
    return d


def _write_nutrition(conn, recipe_id: int, result: dict) -> None:
    conn.execute("DELETE FROM ingredients WHERE recipe_id = ?", (recipe_id,))
    for ing in result["ingredients"]:
        conn.execute(
            "INSERT INTO ingredients (recipe_id, position, name, amount, grams, gram_method, fdc_id,"
            " usda_description, calories, protein_g, carbs_g, fat_g, fiber_g)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (recipe_id, ing["position"], ing["name"], ing["amount"], ing["grams"], ing["gram_method"],
             ing["fdc_id"], ing["usda_description"], *[ing[f] for f in FIELDS]),
        )
    p = result["per_serving"]
    conn.execute(
        "INSERT OR REPLACE INTO nutrition (recipe_id, calories, protein_g, carbs_g, fat_g, fiber_g,"
        " matched_count, total_count) VALUES (?,?,?,?,?,?,?,?)",
        (recipe_id, *[p[f] for f in FIELDS], result["matched_count"], result["total_count"]),
    )
    conn.execute("UPDATE recipes SET category = ?, servings = ?, servings_estimated = ? WHERE id = ?",
                 (result["category"], result["servings"], int(result["servings_estimated"]), recipe_id))


def create_recipe(data: dict, source: str = "user", source_ref: str = None) -> dict:
    servings = data.get("servings")   # None = unknown, estimated from the ingredients
    result = calculate(data.get("ingredients", []), servings)
    with closing(get_db()) as conn, conn:
        return insert_recipe(conn, data, result, source, source_ref)


def insert_recipe(conn, data, result, source, source_ref):
    cur = conn.execute(
        "INSERT INTO recipes (title, description, instructions, prep_time_min, servings, meal_type,"
        " cuisine, image_url, source, source_ref) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (data["title"].strip(), (data.get("description") or "").strip(), data["instructions"].strip(),
         data.get("prep_time_min"), result["servings"], data.get("meal_type") or "", data.get("cuisine") or "",
         data.get("image_url") or None, source, source_ref),
    )
    recipe_id = cur.lastrowid
    _write_nutrition(conn, recipe_id, result)
    return {"id": recipe_id, "category": result["category"], "servings": result["servings"],
            "warnings": result["warnings"]}


def update_recipe(recipe_id: int, data: dict):
    with closing(get_db()) as conn:
        exists = conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if not exists:
        return None
    result = calculate(data.get("ingredients", []), data.get("servings"))
    with closing(get_db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone():
            return None
        conn.execute(
            "UPDATE recipes SET title = ?, description = ?, instructions = ?, prep_time_min = ?,"
            " servings = ?, meal_type = ?, cuisine = ?, image_url = ? WHERE id = ?",
            (
                data["title"].strip(),
                (data.get("description") or "").strip(),
                data["instructions"].strip(),
                data.get("prep_time_min"),
                result["servings"],
                data.get("meal_type") or "",
                data.get("cuisine") or "",
                data.get("image_url") or None,
                recipe_id,
            ),
        )
        _write_nutrition(conn, recipe_id, result)
    return {"id": recipe_id, "category": result["category"], "servings": result["servings"],
            "warnings": result["warnings"]}


def recalculate(recipe_id: int):
    with closing(get_db()) as conn, conn:
        conn.execute("BEGIN")
        recipe = conn.execute("SELECT servings, servings_estimated FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
        if not recipe:
            return None
        ings = [dict(r) for r in conn.execute(
            "SELECT name, amount FROM ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,))]
    result = calculate(ings, None if recipe["servings_estimated"] else recipe["servings"])
    with closing(get_db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone():
            return None
        _write_nutrition(conn, recipe_id, result)
    return {"id": recipe_id, "category": result["category"], "servings": result["servings"],
            "warnings": result["warnings"]}


def get_recipe(recipe_id: int):
    with closing(get_db()) as conn, conn:
        conn.execute("BEGIN")
        row = conn.execute(SUMMARY_SQL + " WHERE r.id = ?", (recipe_id,)).fetchone()
        if not row:
            return None
        recipe = _summary(row)
        recipe["instructions"] = conn.execute(
            "SELECT instructions FROM recipes WHERE id = ?", (recipe_id,)).fetchone()[0]
        recipe["ingredients"] = [dict(r) for r in conn.execute(
            "SELECT name, amount, grams, gram_method, fdc_id, usda_description, calories, protein_g,"
            " carbs_g, fat_g, fiber_g FROM ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,))]
    return recipe


def list_recipes(
    search: str = None,
    category: str = None,
    limit: int = 60,
    offset: int = 0,
    max_calories: float = None,
    min_protein: float = None,
    sort_by: str = None,
) -> dict:
    where, params = [], []
    if search:
        for word in pantry.words(search):
            where.append("(word_match(r.title, ?) OR word_match(r.cuisine, ?) OR word_match(r.meal_type, ?) "
                         "OR r.id IN (SELECT recipe_id FROM ingredients WHERE word_match(name, ?)))")
            params.extend([word] * 4)
    if category:
        where.append("r.category = ?")
        params.append(category)
    if max_calories is not None:
        where.append("n.calories IS NOT NULL AND n.calories <= ?")
        params.append(max_calories)
    if min_protein is not None:
        where.append("n.protein_g IS NOT NULL AND n.protein_g >= ?")
        params.append(min_protein)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    order_by = SORT_CLAUSES.get(sort_by or "newest", SORT_CLAUSES["newest"])
    with closing(get_db()) as conn, conn:
        conn.execute("BEGIN")
        conn.create_function("word_match", 2, pantry.text_contains)
        total = conn.execute(
            "SELECT COUNT(*) FROM recipes r LEFT JOIN nutrition n ON n.recipe_id = r.id" + clause,
            params,
        ).fetchone()[0]
        rows = conn.execute(
            SUMMARY_SQL + clause + f" ORDER BY {order_by} LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
    return {"total": total, "items": [_summary(r) for r in rows]}


def delete_recipe(recipe_id: int) -> bool:
    with closing(get_db()) as conn, conn:
        cur = conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
    return cur.rowcount > 0


def categories() -> list:
    with closing(get_db()) as conn, conn:
        rows = conn.execute("SELECT category, COUNT(*) AS count FROM recipes GROUP BY category"
                            " ORDER BY count DESC").fetchall()
    return [dict(r) for r in rows]


def find_by_ingredients(names: list, limit: int = 6) -> list:
    """Prefer recipes needing the fewest extra ingredients, then the most matches."""
    available = {pantry.ingredient_key(name) for name in names} - {""}
    if not available:
        return []
    with closing(get_db()) as conn:
        conn.execute("BEGIN")
        required = defaultdict(list)
        for row in conn.execute("SELECT recipe_id, name FROM ingredients ORDER BY recipe_id, position"):
            required[row["recipe_id"]].append(row["name"])
        ranked = []
        for recipe_id, ingredients in required.items():
            fit = pantry.compare_ingredients(available, ingredients)
            if fit["matched_ingredients"]:
                ranked.append((recipe_id, fit))
        ranked.sort(key=lambda item: (len(item[1]["missing_ingredients"]),
                                      -item[1]["matched_ingredients"], -item[0]))
        results = []
        for recipe_id, fit in ranked[:limit]:
            row = conn.execute(SUMMARY_SQL + " WHERE r.id = ?", (recipe_id,)).fetchone()
            if row:
                results.append({**_summary(row), **fit})
        return results
