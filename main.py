"""Recipe Management System - FastAPI server (REST API + static web page)."""
import os
import time
from contextlib import closing
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from app.schemas import RecipeIn, NutritionPreviewIn, SuggestIn

from app import ai_service, config, meal_plan, pantry, recipes, usda
from app.demo import seed_demo_if_empty
from app.food_images import representative_image
from app.database import get_db, init_db
from app.nutrition import calculate

OPENAPI_TAGS = [
    {"name": "Recipes", "description": "Recipe CRUD, search, filtering, sorting, and nutrition recalculation."},
    {"name": "Nutrition", "description": "USDA-backed nutrition calculation preview."},
    {"name": "AI Suggestions", "description": "Ingredient matching and Google Gemini recipe suggestions."},
    {"name": "Meal Planner & Shopping List", "description": "Weekly meal scheduling, macro totals, and shopping list export."},
    {"name": "System", "description": "Service and configuration status."},
]

app = FastAPI(
    title="Recipe Management System API",
    description="Backend API for recipe management, USDA nutrition calculation, AI suggestions, and weekly meal planning.",
    version="0.5.0",
    openapi_tags=OPENAPI_TAGS,
)
STATIC_DIR = os.path.join(config.BASE_DIR, "static")


@app.on_event("startup")
def startup() -> None:
    init_db()
    seed_demo_if_empty()


class MealPlanIn(BaseModel):
    day: Literal["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    meal_slot: Literal["Breakfast", "Lunch", "Dinner", "Snack"]
    recipe_id: int = Field(ge=1)
    servings: int = Field(default=1, ge=1, le=20)


# ---------- recipes ----------

@app.get("/api/recipes", tags=["Recipes"])
def list_recipes(
    search: Optional[str] = None,
    ingredient: Optional[str] = None,
    category: Optional[str] = None,
    max_calories: Optional[float] = Query(default=None, ge=0),
    min_protein: Optional[float] = Query(default=None, ge=0),
    sort_by: Optional[Literal["newest", "calories_asc", "calories_desc", "protein_desc", "prep_time_asc"]] = None,
    limit: int = 60,
    offset: int = 0,
):
    effective_search = search if search is not None else ingredient
    return recipes.list_recipes(
        effective_search,
        category,
        min(max(limit, 1), 200),
        max(offset, 0),
        max_calories=max_calories,
        min_protein=min_protein,
        sort_by=sort_by,
    )


@app.get("/api/recipes/{recipe_id}", tags=["Recipes"])
def get_recipe(recipe_id: int):
    recipe = recipes.get_recipe(recipe_id)
    if not recipe:
        raise HTTPException(404, "Recipe not found.")
    return recipe


@app.post("/api/recipes", status_code=201, tags=["Recipes"])
def add_recipe(data: RecipeIn):
    return recipes.create_recipe(data.model_dump(), source="user")


@app.put("/api/recipes/{recipe_id}", tags=["Recipes"])
def update_recipe(recipe_id: int, data: RecipeIn):
    result = recipes.update_recipe(recipe_id, data.model_dump())
    if not result:
        raise HTTPException(404, "Recipe not found.")
    return result


@app.post("/api/recipes/{recipe_id}/recalculate", tags=["Recipes"])
def recalculate(recipe_id: int):
    result = recipes.recalculate(recipe_id)
    if not result:
        raise HTTPException(404, "Recipe not found.")
    return result


@app.delete("/api/recipes/{recipe_id}", tags=["Recipes"])
def delete_recipe(recipe_id: int):
    if not recipes.delete_recipe(recipe_id):
        raise HTTPException(404, "Recipe not found.")
    return {"deleted": recipe_id}


@app.get("/api/ingredients", tags=["Recipes"])
def ingredient_choices():
    with closing(get_db()) as conn:
        saved = [row[0] for row in conn.execute("SELECT DISTINCT name FROM ingredients")]
    choices = {}
    for label in [*usda.QUERY_ALIASES, *pantry.ALIASES, *saved]:
        key = pantry.ingredient_key(label)
        if key:
            choices.setdefault(key, set()).add(label)
    return [{"name": key, "aliases": sorted(labels)} for key, labels in sorted(choices.items())]


@app.get("/api/categories", tags=["Recipes"])
def categories():
    return recipes.categories()


# ---------- nutrition ----------

@app.post("/api/nutrition/preview", tags=["Nutrition"])
def nutrition_preview(data: NutritionPreviewIn):
    """Calculate nutrition for an ingredient list without saving anything."""
    return calculate([i.model_dump() for i in data.ingredients], data.servings)


# ---------- AI suggestions ----------

@app.post("/api/ai/matches", tags=["AI Suggestions"])
def ai_matches(data: SuggestIn):
    """Only the stored recipes that use the ingredients (fast, no AI)."""
    return recipes.find_by_ingredients([n for n in data.ingredients if n.strip()])


@app.post("/api/ai/suggest", tags=["AI Suggestions"])
def ai_suggest(data: SuggestIn):
    """Stored recipes that use the ingredients + one new recipe written by Gemini."""
    names = [n.strip() for n in data.ingredients if n.strip()]
    if not names:
        raise HTTPException(400, "Enter at least one ingredient.")
    response = {"matches": recipes.find_by_ingredients(names), "ai_recipe": None, "ai_error": None}
    try:
        recipe = ai_service.suggest_recipe(names, data.notes or "")
        available = {pantry.ingredient_key(name) for name in names}
        fit = pantry.compare_ingredients(available, (item["name"] for item in recipe["ingredients"]))
        if not fit["matched_ingredients"]:
            raise ai_service.AIError("The suggestion did not use any listed ingredient. Try again.")
        recipe.update(fit)
        recipe["representative_image"] = representative_image(item["name"] for item in recipe["ingredients"])
        started = time.time()
        recipe["nutrition"] = calculate(recipe["ingredients"], recipe["servings"])
        print(f"[AI] USDA nutrition for the AI recipe took {time.time() - started:.1f} s", flush=True)
        response["ai_recipe"] = recipe
    except ai_service.AIError as e:
        response["ai_error"] = str(e)
    return response


@app.post("/api/ai/save", status_code=201, tags=["AI Suggestions"])
def ai_save(data: RecipeIn):
    return recipes.create_recipe(data.model_dump(), source="ai")


# ---------- meal planner & shopping list ----------

@app.get("/api/meal-plan", tags=["Meal Planner & Shopping List"])
def get_meal_plan():
    return meal_plan.get_plan()


@app.post("/api/meal-plan", status_code=201, tags=["Meal Planner & Shopping List"])
def add_meal_plan_entry(data: MealPlanIn):
    entry = meal_plan.add_entry(data.day, data.meal_slot, data.recipe_id, data.servings)
    if not entry:
        raise HTTPException(404, "Recipe not found.")
    return entry


@app.delete("/api/meal-plan/{entry_id}", tags=["Meal Planner & Shopping List"])
def delete_meal_plan_entry(entry_id: int):
    if not meal_plan.delete_entry(entry_id):
        raise HTTPException(404, "Meal plan entry not found.")
    return {"deleted": entry_id}


@app.delete("/api/meal-plan", tags=["Meal Planner & Shopping List"])
def clear_meal_plan():
    return {"cleared": meal_plan.clear_plan()}


@app.get("/api/meal-plan/shopping-list", tags=["Meal Planner & Shopping List"])
def get_shopping_list(
    have: Optional[str] = None,
    format: Literal["json", "txt"] = "json",
):
    have_list = [part.strip() for part in have.split(",") if part.strip()] if have else []
    data = meal_plan.generate_shopping_list(have_list)
    if format == "txt":
        return PlainTextResponse(
            meal_plan.format_shopping_list_txt(data),
            headers={"Content-Disposition": 'attachment; filename="shopping-list.txt"'},
        )
    return data


# ---------- status ----------

@app.get("/api/status", tags=["System"])
def status():
    with closing(get_db()) as conn:
        count = conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
    return {
        "recipes": count,
        "ai_configured": ai_service.is_configured(),
        "ai_model": config.GEMINI_MODEL,
        "usda_key": "personal" if config.USDA_API_KEY != "DEMO_KEY" else "DEMO_KEY",
    }


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


if __name__ == "__main__":
    import uvicorn
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("main:app", host=host, port=port, reload=False)
