"""Offline tests for recipe updates, filtering/sorting, meal planner, and shopping list."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import main
from app import database, demo, usda


async def send_request(method, path, data=None, query=None):
    body = json.dumps(data).encode() if data is not None else b""
    query_str = urlencode(query) if query else ""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": query_str.encode(),
        "headers": [(b"content-type", b"application/json")],
        "server": ("test", 80),
        "client": ("test", 1),
    }
    messages = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        messages.append(message)

    await main.app(scope, receive, send)
    payload = b"".join(m.get("body", b"") for m in messages)
    headers = dict(messages[0].get("headers", []))
    return messages[0]["status"], payload, headers


class MealPlanAndRecipeUpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "recipes.db")
        db_path = patch.object(database, "DB_PATH", self.path)
        db_path.start()
        self.addCleanup(db_path.stop)
        main.startup()

    def request(self, method, path, data=None, status=200, raw=False, **query):
        code, payload, _ = asyncio.run(send_request(method, path, data, query))
        self.assertEqual(code, status, payload.decode("utf-8", errors="replace"))
        return payload.decode("utf-8") if raw else json.loads(payload)

    def test_update_recipe_recalculates_nutrition_and_category(self):
        updated_payload = {
            "title": "High-Protein Egg Bowl",
            "description": "Updated high-protein recipe",
            "instructions": "1. Whisk eggs.\n2. Cook gently in a pan.",
            "servings": 1,
            "prep_time_min": 12,
            "meal_type": "Breakfast",
            "cuisine": "Homemade",
            "ingredients": [{"name": "egg", "amount": "250 g"}],
        }
        with patch.object(usda, "lookup", side_effect=lambda name: demo.demo_food(name)):
            res = self.request("PUT", "/api/recipes/1", updated_payload)
            self.assertEqual(res["id"], 1)
            self.assertEqual(res["category"], "Keto-friendly")
            self.assertEqual(res["servings"], 1)

            detail = self.request("GET", "/api/recipes/1")
            self.assertEqual(detail["title"], "High-Protein Egg Bowl")
            self.assertEqual(detail["prep_time_min"], 12)
            self.assertEqual(detail["nutrition"]["protein_g"], 31.4)

            self.request("PUT", "/api/recipes/9999", updated_payload, status=404)

    def test_list_recipes_filter_and_sort(self):
        low_cal = self.request("GET", "/api/recipes", max_calories=100)
        self.assertEqual(low_cal["total"], 1)
        self.assertEqual(low_cal["items"][0]["title"], "Tomato and onion salad")

        high_prot = self.request("GET", "/api/recipes", min_protein=10)
        self.assertEqual(high_prot["total"], 1)
        self.assertEqual(high_prot["items"][0]["title"], "Tomato and onion omelette")

        asc = self.request("GET", "/api/recipes", sort_by="calories_asc")["items"]
        self.assertEqual([r["nutrition"]["calories"] for r in asc], sorted(r["nutrition"]["calories"] for r in asc))

        desc = self.request("GET", "/api/recipes", sort_by="calories_desc")["items"]
        self.assertEqual([r["nutrition"]["calories"] for r in desc], sorted((r["nutrition"]["calories"] for r in desc), reverse=True))

        prot = self.request("GET", "/api/recipes", sort_by="protein_desc")["items"]
        self.assertEqual([r["nutrition"]["protein_g"] for r in prot], sorted((r["nutrition"]["protein_g"] for r in prot), reverse=True))

        with patch.object(usda, "lookup", side_effect=lambda name: demo.demo_food(name)):
            self.request("PUT", "/api/recipes/1", {
                "title": "Quick Salad",
                "instructions": "Toss everything together.",
                "servings": 2,
                "prep_time_min": 5,
                "ingredients": [{"name": "tomato", "amount": "200 g"}],
            })
        prep = self.request("GET", "/api/recipes", sort_by="prep_time_asc")["items"]
        self.assertEqual(prep[0]["title"], "Quick Salad")

    def test_meal_plan_crud_and_nutrition_totals(self):
        e1 = self.request("POST", "/api/meal-plan", {
            "day": "Wednesday", "meal_slot": "Dinner", "recipe_id": 3, "servings": 2,
        }, status=201)
        e2 = self.request("POST", "/api/meal-plan", {
            "day": "Monday", "meal_slot": "Breakfast", "recipe_id": 1, "servings": 1,
        }, status=201)
        self.request("POST", "/api/meal-plan", {
            "day": "Monday", "meal_slot": "Lunch", "recipe_id": 9999, "servings": 1,
        }, status=404)

        plan = self.request("GET", "/api/meal-plan")
        self.assertEqual(plan["total_meals"], 2)
        self.assertEqual(list(plan["days"].keys()), ["Monday", "Wednesday"])
        self.assertEqual(plan["days"]["Monday"]["daily_totals"]["calories"], 116.2)
        self.assertEqual(plan["days"]["Wednesday"]["daily_totals"]["calories"], 52.0)
        self.assertEqual(plan["weekly_totals"]["calories"], 168.2)

        self.request("DELETE", f"/api/meal-plan/{e2['id']}")
        self.request("DELETE", f"/api/meal-plan/{e2['id']}", status=404)
        after_delete = self.request("GET", "/api/meal-plan")
        self.assertEqual(after_delete["total_meals"], 1)

        cleared = self.request("DELETE", "/api/meal-plan")
        self.assertEqual(cleared["cleared"], 1)
        self.assertEqual(self.request("GET", "/api/meal-plan")["total_meals"], 0)
        self.assertEqual(e1["recipe_id"], 3)

    def test_deleting_recipe_cascades_meal_plan(self):
        self.request("POST", "/api/meal-plan", {
            "day": "Friday", "meal_slot": "Breakfast", "recipe_id": 1, "servings": 1,
        }, status=201)
        self.assertEqual(self.request("GET", "/api/meal-plan")["total_meals"], 1)
        self.request("DELETE", "/api/recipes/1")
        self.assertEqual(self.request("GET", "/api/meal-plan")["total_meals"], 0)

    def test_shopping_list_aggregates_scales_filters_and_exports_txt(self):
        # Recipe 1 (servings=2): egg 150g, tomato 100g -> planned 2 servings => 150g egg, 100g tomato
        self.request("POST", "/api/meal-plan", {
            "day": "Monday", "meal_slot": "Breakfast", "recipe_id": 1, "servings": 2,
        }, status=201)
        # Recipe 3 (servings=2): tomato 200g, onion 40g -> planned 1 serving => 100g tomato, 20g onion
        self.request("POST", "/api/meal-plan", {
            "day": "Monday", "meal_slot": "Lunch", "recipe_id": 3, "servings": 1,
        }, status=201)

        full = self.request("GET", "/api/meal-plan/shopping-list")
        self.assertEqual(full["total_planned_meals"], 2)
        self.assertEqual(full["total_items"], 3)
        by_key = {item["ingredient"]: item for item in full["items"]}
        self.assertEqual(by_key["egg"]["total_grams"], 150.0)
        self.assertEqual(by_key["tomato"]["total_grams"], 200.0)
        self.assertEqual(by_key["onion"]["total_grams"], 20.0)

        filtered = self.request("GET", "/api/meal-plan/shopping-list", have="yumurta")
        self.assertEqual(filtered["total_items"], 2)
        self.assertEqual([x["ingredient"] for x in filtered["excluded_have"]], ["egg"])

        txt = self.request("GET", "/api/meal-plan/shopping-list", have="egg", format="txt", raw=True)
        self.assertIn("NutriChef Shopping List (2 planned meals)", txt)
        self.assertIn("[ ] tomato - 200.0 g", txt)
        self.assertIn("[x] egg", txt)
