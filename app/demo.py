"""Install the offline presentation recipes once, on first start with an empty collection."""
from contextlib import closing

from app.database import get_db
from app.nutrition import FIELDS, calculate
from app.recipes import insert_recipe

# USDA FoodData Central, SR Legacy. Values per 100 g in FIELDS order.
# https://fdc.nal.usda.gov/food-details/{fdc_id}/nutrients
FOODS = {
    "egg": (171287, "Egg, whole, raw, fresh", (143, 12.56, 0.72, 9.51, 0)),
    "tomato": (170457, "Tomatoes, red, ripe, raw, year round average", (18, 0.88, 3.89, 0.2, 1.2)),
    "onion": (170000, "Onions, raw", (40, 1.1, 9.34, 0.1, 1.7)),
}

DEMO_RECIPES = [
    ("tomato-eggs", "Tomato scrambled eggs", [("egg", "150 g"), ("tomato", "100 g")],
     "Dice the tomato and soften in a nonstick pan. Beat the eggs, add to the pan and stir until set."),
    ("onion-tomato-eggs", "Tomato and onion omelette", [("egg", "150 g"), ("tomato", "100 g"), ("onion", "50 g")],
     "Thinly slice the onion and tomato. Cook in a covered nonstick pan until soft. Add the beaten eggs and cook until set."),
    ("tomato-onion-salad", "Tomato and onion salad", [("tomato", "200 g"), ("onion", "40 g")],
     "Wash and slice the tomato. Peel and thinly slice the onion. Toss together and serve."),
]


def demo_food(name):
    fdc_id, description, values = FOODS[name]
    return {"fdc_id": fdc_id, "description": description, "per_100g": dict(zip(FIELDS, values)), "measures": []}


def seed_demo_if_empty():
    with closing(get_db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("PRAGMA user_version").fetchone()[0] >= 1:
            return
        if not conn.execute("SELECT 1 FROM recipes LIMIT 1").fetchone():
            # Make rechecking these recipes possible offline, using the same FDC records.
            for name, (fdc_id, description, nutrients) in FOODS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO usda_cache "
                    "(query, fdc_id, description, data_type, calories, protein_g, carbs_g, fat_g, fiber_g) "
                    "VALUES (?, ?, ?, 'SR Legacy', ?, ?, ?, ?, ?)",
                    (name, fdc_id, description, *nutrients),
                )
            for ref, title, amounts, instructions in DEMO_RECIPES:
                ingredients = [{"name": name, "amount": amount} for name, amount in amounts]
                data = {"title": title, "ingredients": ingredients, "instructions": instructions, "servings": 2}
                result = calculate(ingredients, 2, lookup=demo_food)
                insert_recipe(conn, data, result, source="demo", source_ref=ref)
        conn.execute("PRAGMA user_version = 1")
