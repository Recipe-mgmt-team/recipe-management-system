"""Use the same ingredient identity for stored recipes and Gemini suggestions."""
import re
from unicodedata import combining, normalize

# Keep products such as tomato paste, egg noodles and onion powder distinct.
ALIASES = {
    "yumurta": "egg", "yumurtalar": "egg", "eggs": "egg", "whole egg": "egg",
    "domates": "tomato", "tomatoes": "tomato", "patates": "potato", "potatoes": "potato",
    "sogan": "onion", "onions": "onion", "sarimsak": "garlic", "garlic cloves": "garlic", "garlic clove": "garlic",
    "pirinc": "rice", "tavuk": "chicken", "tavuk gogsu": "chicken breast",
    "chicken breasts": "chicken breast", "peynir": "cheese", "sut": "milk",
    "zeytinyagi": "olive oil", "extra virgin olive oil": "olive oil",
    "tuz": "salt", "table salt": "salt", "su": "water", "karabiber": "black pepper",
    "biber": "bell pepper", "mantar": "mushroom", "mushrooms": "mushroom",
    "patlican": "eggplant", "aubergine": "eggplant", "aubergines": "eggplant",
    "havuc": "carrot", "carrots": "carrot", "makarna": "pasta",
    "kabak": "zucchini", "courgette": "zucchini",
    "tereyagi": "butter", "un": "flour", "mercimek": "lentil", "lentils": "lentil",
}
PREPARATION = {"fresh", "chopped", "diced", "sliced", "peeled", "beaten", "large", "medium", "small"}


def words(text):
    folded = normalize("NFKD", text.casefold().replace("ı", "i"))
    return re.findall(r"[^\W_]+", "".join(c for c in folded if not combining(c)))


def ingredient_key(name):
    tokens = words(name)
    key = " ".join(w for w in tokens if w not in PREPARATION) or " ".join(tokens)
    return ALIASES.get(key, key)


def text_contains(text, term):
    term_key = ingredient_key(term)
    tokens = words(text or "")
    return term in tokens or term_key == ingredient_key(text or "") or any(
        ALIASES.get(word, word) == term_key for word in tokens
    )


def compare_ingredients(available_keys, required_names):
    required = {}
    for name in required_names:
        key = ingredient_key(name)
        if key:
            required.setdefault(key, name)
    matched = [name for key, name in required.items() if key in available_keys]
    missing = [name for key, name in required.items() if key not in available_keys]
    return {"matched_ingredients": len(matched), "used_ingredients": matched,
            "missing_ingredients": missing}
