"""Offline API workflow with the real routes, SQLite repository and HTTP response parser."""
import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import main
from app import ai_service, config, database, demo, pantry, recipes, usda


async def send_request(method, path, data, query):
    body = json.dumps(data).encode() if data is not None else b""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "http",
             "method": method, "path": path, "raw_path": path.encode(), "query_string": urlencode(query).encode(),
             "headers": [(b"content-type", b"application/json")], "server": ("test", 80), "client": ("test", 1)}
    messages = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        messages.append(message)

    await main.app(scope, receive, send)
    payload = b"".join(m.get("body", b"") for m in messages)
    return messages[0]["status"], json.loads(payload)


class RecipeFlowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "recipes.db")
        db_path = patch.object(database, "DB_PATH", self.path)
        db_path.start()
        self.addCleanup(db_path.stop)
        main.startup()

    def request(self, method, path, data=None, status=200, **query):
        code, response = asyncio.run(send_request(method, path, data, query))
        self.assertEqual(code, status, response)
        return response

    def test_rank_by_missing_and_normalize_ingredient_names(self):
        matches = self.request("POST", "/api/ai/matches", {"ingredients": ["yumurta", "tomatoes", "egg"]})
        self.assertEqual(matches[0]["title"], "Tomato scrambled eggs")
        self.assertEqual(matches[0]["missing_ingredients"], [])
        self.assertEqual(matches[0]["matched_ingredients"], 2)
        self.assertEqual(matches[1]["missing_ingredients"], ["onion"])
        self.assertEqual(pantry.compare_ingredients({"egg"}, ["Eggplant"])["matched_ingredients"], 0)
        self.assertFalse(pantry.text_contains("Eggplant salad", "egg"))
        self.assertEqual(self.request("GET", "/api/recipes", search="domates")["total"], 3)

    def test_demo_survives_restart_and_respects_deleted_recipes(self):
        saved = self.request("GET", "/api/recipes")["items"]
        self.assertEqual(len(saved), 3)
        self.assertTrue(all(row["nutrition"]["status"] == "complete" for row in saved))
        for row in saved:
            recipes.delete_recipe(row["id"])
        main.startup()
        self.assertEqual(self.request("GET", "/api/recipes")["total"], 0)

    def test_suggest_save_list_detail_with_missing_ingredient(self):
        recipe = {"title": "Oven eggs", "instructions": "Beat the eggs and bake until set.",
                  "servings": 2, "ingredients": [{"name": "egg", "amount": "100 g"},
                                                {"name": "cheese", "amount": "25 g"}]}
        gemini = Mock(status_code=200)
        gemini.json.return_value = {"candidates": [{"content": {"parts": [{"text": json.dumps(recipe)}]}}]}
        def lookup(name):
            return demo.demo_food(name) if name in demo.FOODS else None

        with patch.object(config, "GEMINI_API_KEY", "local-test-only"), \
             patch.object(ai_service.requests, "post", return_value=gemini) as remote, \
             patch.object(usda, "lookup", side_effect=lookup):
            suggestion = self.request("POST", "/api/ai/suggest", {"ingredients": ["eggs"]})["ai_recipe"]
            self.assertEqual(suggestion["missing_ingredients"], ["cheese"])
            self.assertEqual(suggestion["nutrition"]["status"], "partial")
            self.assertEqual(suggestion["nutrition"]["category"], "Uncategorized")
            saved = self.request("POST", "/api/ai/save", suggestion, status=201)
            remote.assert_called_once()

        listed = self.request("GET", "/api/recipes", search="Oven eggs")["items"]
        self.assertEqual([r["id"] for r in listed], [saved["id"]])
        detail = self.request("GET", f"/api/recipes/{saved['id']}")
        self.assertEqual((detail["source"], detail["category"]), ("ai", "Uncategorized"))
        self.assertEqual(detail["nutrition"]["calories"], 71.5)
        self.assertEqual(detail["nutrition"]["status"], "partial")

    def test_unrelated_suggestion_is_excluded(self):
        with patch.object(ai_service, "suggest_recipe", return_value={"ingredients": [{"name": "eggplant"}]}):
            result = self.request("POST", "/api/ai/suggest", {"ingredients": ["egg"]})
        self.assertIsNone(result["ai_recipe"])
        self.assertTrue(result["matches"])
        self.assertTrue(result["ai_error"])

    def test_zero_unavailable_and_unmeasured_are_distinct(self):
        salt = {"fdc_id": 1, "description": "Salt", "per_100g": dict.fromkeys(demo.FIELDS, 0), "measures": []}
        def preview(ingredients):
            return self.request("POST", "/api/nutrition/preview", {"ingredients": ingredients})

        with patch.object(usda, "lookup", side_effect=lambda name: salt if name == "salt" else None):
            unknown = preview([{"name": "unknown food", "amount": "15 g"}])
            zero = preview([{"name": "salt", "amount": "1 g"}])
            partial = preview([{"name": "salt", "amount": "1 g"}, {"name": "unknown food", "amount": ""}])
        self.assertEqual((unknown["status"], unknown["per_serving"]["calories"]), ("unavailable", None))
        self.assertEqual((zero["status"], zero["per_serving"]["calories"]), ("complete", 0))
        self.assertEqual((partial["status"], partial["category"]), ("partial", "Uncategorized"))

    def test_migrate_legacy_zero_and_partial_records(self):
        legacy = str(Path(self.path).with_name("legacy.db"))
        with patch.object(database, "DB_PATH", legacy):
            with closing(sqlite3.connect(legacy)) as conn:
                old = database.NUTRITION_SCHEMA.replace(" REAL,", " REAL NOT NULL DEFAULT 0,")
                conn.executescript(database.SCHEMA.replace(database.NUTRITION_SCHEMA, old))
                for rid, matched in [(1, 0), (2, 1)]:
                    conn.execute("INSERT INTO recipes(id,title,instructions,category) VALUES (?, 'Example','Cook','Low carb')", (rid,))
                    conn.execute("INSERT INTO ingredients(recipe_id,name,grams,amount) VALUES (?, 'unknown',100,'100 g')", (rid,))
                    if matched:
                        conn.execute("INSERT INTO ingredients(recipe_id,name,grams,amount,fdc_id) VALUES (?, 'egg',100,'100 g',171287)", (rid,))
                    conn.execute("INSERT INTO nutrition VALUES (?, ?, 0,0,0,0,?,?)", (rid, matched * 143, matched, matched + 1))
                conn.commit()
            main.startup()
            self.assertEqual(recipes.list_recipes()["total"], 2)
            self.assertIsNone(recipes.get_recipe(1)["nutrition"]["calories"])
            self.assertEqual(recipes.get_recipe(2)["nutrition"]["status"], "partial")
            self.assertEqual(recipes.get_recipe(2)["category"], "Uncategorized")

    def test_reject_blank_fields(self):
        self.request("POST", "/api/ai/matches", {"ingredients": ["   "]}, status=422)
        self.request("POST", "/api/recipes", {"title": "   ", "instructions": "Bake it",
                     "ingredients": [{"name": "egg"}]}, status=422)

    def test_unreadable_response_keeps_matches(self):
        bad = Mock(status_code=200)
        with patch.object(config, "GEMINI_API_KEY", "local-test-only"), patch.object(
                ai_service.requests, "post", return_value=bad):
            for payload in [None, {"candidates": [None]}, {"promptFeedback": {"blockReason": "SAFETY"}}]:
                bad.json.return_value = payload
                result = self.request("POST", "/api/ai/suggest", {"ingredients": ["egg"]})
                self.assertTrue(result["matches"])
                self.assertTrue(result["ai_error"])
                self.assertIsNone(result["ai_recipe"])

    def test_timeout_fallback(self):
        valid = {"title": "Eggs", "instructions": ["Cook eggs"], "ingredients": [{"name": "egg"}]}
        response = Mock(status_code=200)
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": json.dumps(valid)}]}}]}
        with patch.multiple(config, GEMINI_API_KEY="local-test-only", GEMINI_MODEL="first",
                            GEMINI_FALLBACK_MODEL="second"), patch.object(
                ai_service.requests, "post", side_effect=[ai_service.requests.Timeout(), response]) as send:
            self.assertEqual(ai_service.suggest_recipe(["egg"])["instructions"], "1. Cook eggs")
            self.assertIn("/second:", send.call_args.args[0])

    def test_invalid_generated_fields(self):
        recipe = {"title": "Eggs", "instructions": "Cook eggs", "ingredients": [{"name": "egg"}]}
        for fields in [{"servings": True}, {"servings": 51}, {"prep_time_min": -1},
                       {"ingredients": [{"name": " "}]}, {"instructions": [""]}]:
            with self.assertRaises(ai_service.AIError):
                ai_service._validate({**recipe, **fields})

    def test_failed_save_rolls_back(self):
        before = recipes.list_recipes()["total"]
        with patch.object(recipes, "_write_nutrition", side_effect=sqlite3.IntegrityError):
            with self.assertRaises(sqlite3.IntegrityError):
                recipes.create_recipe({"title": "Eggs", "instructions": "Bake eggs",
                                       "ingredients": [{"name": "egg", "amount": "100 g"}]})
        self.assertEqual(recipes.list_recipes()["total"], before)

    def test_failed_usda_response_not_cached(self):
        bad = Mock(status_code=200)
        bad.json.return_value = {}
        with patch.object(usda.requests, "post", return_value=bad):
            with self.assertRaises(usda.UsdaError):
                usda.search_fdc("egg")
