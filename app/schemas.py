from typing import Annotated, List, Optional
from pydantic import BaseModel, ConfigDict, Field


class InputModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, allow_inf_nan=False)


class Ingredient(InputModel):
    name: str = Field(min_length=1, max_length=120)
    amount: Optional[str] = Field(default="", max_length=120)


class RecipeIn(InputModel):
    title: str = Field(min_length=2, max_length=150)
    description: Optional[str] = ""
    instructions: str = Field(min_length=5)
    servings: int = Field(default=2, ge=1, le=50)
    prep_time_min: Optional[int] = Field(default=None, ge=0, le=1440)
    meal_type: Optional[str] = ""
    cuisine: Optional[str] = ""
    image_url: Optional[str] = None
    ingredients: List[Ingredient] = Field(min_length=1, max_length=100)


class NutritionPreviewIn(InputModel):
    servings: int = Field(default=2, ge=1, le=50)
    ingredients: List[Ingredient] = Field(max_length=100)


class SuggestIn(InputModel):
    ingredients: List[Annotated[str, Field(min_length=1, max_length=120)]] = Field(min_length=1, max_length=100)
    notes: Optional[str] = Field(default="", max_length=2000)
