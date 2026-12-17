"""SQLite storage: recipes, their ingredients, per-serving nutrition and a USDA cache."""
import os
import sqlite3

from app.config import DB_PATH

NUTRITION_SCHEMA = """CREATE TABLE IF NOT EXISTS nutrition (
    recipe_id     INTEGER PRIMARY KEY REFERENCES recipes(id) ON DELETE CASCADE,
    calories      REAL,
    protein_g     REAL,
    carbs_g       REAL,
    fat_g         REAL,
    fiber_g       REAL,
    matched_count INTEGER NOT NULL DEFAULT 0,
    total_count   INTEGER NOT NULL DEFAULT 0
)"""

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS recipes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL,
    description   TEXT DEFAULT '',
    instructions  TEXT NOT NULL,
    prep_time_min INTEGER,
    servings      INTEGER NOT NULL DEFAULT 4,
    servings_estimated INTEGER NOT NULL DEFAULT 0,
    category      TEXT NOT NULL DEFAULT 'Uncategorized',
    meal_type     TEXT DEFAULT '',
    cuisine       TEXT DEFAULT '',
    image_url     TEXT,
    source        TEXT NOT NULL DEFAULT 'user',   -- user | ai | themealdb
    source_ref    TEXT,                           -- e.g. TheMealDB id
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ingredients (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id        INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    position         INTEGER NOT NULL DEFAULT 0,
    name             TEXT NOT NULL,
    amount           TEXT DEFAULT '',
    grams            REAL DEFAULT 0,
    gram_method      TEXT DEFAULT '',
    fdc_id           INTEGER,
    usda_description TEXT,
    calories         REAL DEFAULT 0,
    protein_g        REAL DEFAULT 0,
    carbs_g          REAL DEFAULT 0,
    fat_g            REAL DEFAULT 0,
    fiber_g          REAL DEFAULT 0
);

-- Values are per serving.
{NUTRITION_SCHEMA};

-- One row per looked-up ingredient name, so USDA is asked only once per food.
CREATE TABLE IF NOT EXISTS usda_cache (
    query         TEXT PRIMARY KEY,
    fdc_id        INTEGER,
    description   TEXT,
    data_type     TEXT,
    calories      REAL, protein_g REAL, carbs_g REAL, fat_g REAL, fiber_g REAL,
    measures_json TEXT,
    fetched_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS meal_plan (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    day        TEXT NOT NULL,
    meal_slot  TEXT NOT NULL,
    recipe_id  INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    servings   INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ingredients_recipe ON ingredients(recipe_id);
CREATE INDEX IF NOT EXISTS idx_ingredients_name ON ingredients(name);
CREATE INDEX IF NOT EXISTS idx_meal_plan_day ON meal_plan(day, meal_slot);
CREATE UNIQUE INDEX IF NOT EXISTS idx_recipes_source ON recipes(source, source_ref);
"""


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    parent = os.path.dirname(DB_PATH)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = get_db()
    try:
        conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(recipes)")]
        if "servings_estimated" not in cols:
            conn.execute("ALTER TABLE recipes ADD COLUMN servings_estimated INTEGER NOT NULL DEFAULT 0")
            conn.execute("UPDATE recipes SET servings_estimated = 1 WHERE source = 'themealdb'")
        fields = ("calories", "protein_g", "carbs_g", "fat_g", "fiber_g")
        info = conn.execute("PRAGMA table_info(nutrition)").fetchall()
        if any(c["name"] == "calories" and c["notnull"] for c in info):
            conn.execute("ALTER TABLE nutrition RENAME TO nutrition_legacy")
            conn.execute(NUTRITION_SCHEMA)
            values = ", ".join(f"CASE WHEN matched_count > 0 THEN {f} END" for f in fields)
            conn.execute(f"INSERT INTO nutrition SELECT recipe_id, {values}, matched_count, total_count "
                         "FROM nutrition_legacy")
            conn.execute("DROP TABLE nutrition_legacy")
            # Older versions treated an empty amount as one piece. Rebuild just those summaries.
            affected = conn.execute("SELECT DISTINCT recipe_id FROM ingredients "
                                    "WHERE trim(COALESCE(amount, '')) = '' AND grams > 0").fetchall()
            conn.execute("UPDATE ingredients SET grams = 0, gram_method = 'not measured' "
                         "WHERE trim(COALESCE(amount, '')) = '' AND grams > 0")
            clear = ", ".join(f"{f} = NULL" for f in fields)
            conn.execute(f"UPDATE ingredients SET {clear} WHERE fdc_id IS NULL OR grams <= 0")
            for row in affected:
                rid = row["recipe_id"]
                servings = conn.execute("SELECT servings FROM recipes WHERE id=?", (rid,)).fetchone()[0]
                sums = ", ".join(f"ROUND(SUM({f}) / ?, 1)" for f in fields)
                totals = conn.execute(f"SELECT {sums}, COUNT(fdc_id), COUNT(*) FROM ingredients "
                                      "WHERE recipe_id=? AND grams>0", (*([servings] * len(fields)), rid)).fetchone()
                setters = ", ".join(f"{f}=?" for f in fields)
                conn.execute(f"UPDATE nutrition SET {setters}, matched_count=?, total_count=? WHERE recipe_id=?",
                             (*totals, rid))
            conn.execute("""
                UPDATE recipes SET category = 'Uncategorized' WHERE id IN (
                    SELECT recipe_id FROM nutrition n WHERE n.matched_count = 0
                    OR n.matched_count != (SELECT COUNT(*) FROM ingredients WHERE recipe_id=n.recipe_id)
                )
            """)
        conn.commit()
    finally:
        conn.close()
