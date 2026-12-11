"""Representative local images selected by the ingredients in a recipe."""
from app.pantry import ingredient_key

# Exact multi-ingredient combinations come before broader ingredient families.
MATCHES = (
    ("omelette", ({"egg"}, {"tomato"}, {"onion"})),
    ("tomato-eggs", ({"egg"}, {"tomato"})),
    ("chicken-rice", ({"chicken", "chicken breast", "chicken thigh", "chicken thighs"}, {"rice", "basmati rice"})),
    ("tomato-pasta", ({"pasta", "spaghetti", "penne", "penne rigate"}, {"tomato", "tomato puree", "tomato sauce"})),
    ("tomato-salad", ({"tomato"}, {"onion"})),
    ("lentils", ({"lentil", "red lentil", "red lentils"},)),
    ("mushrooms", ({"mushroom"},)),
    ("potatoes", ({"potato"},)),
    ("omelette", ({"egg"},)),
)


def representative_image(names):
    foods = {ingredient_key(name) for name in names}
    for filename, groups in MATCHES:
        if all(foods & group for group in groups):
            return f"/static/food/{filename}.jpg"
    return "/static/food/kitchen.jpg"
