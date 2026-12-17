"""序列化辅助函数。"""
from ..models import Recipe
from ..schemas import RecipeOut


def recipe_to_out(r: Recipe) -> RecipeOut:
    return RecipeOut(
        id=r.id,
        title=r.title,
        source=r.source,
        category=getattr(r, "category", None),
        source_url=r.source_url,
        ingredients=r.ingredients_list,
        steps=r.steps_list,
        description=r.description,
        image_url=r.image_url(),
        created_at=r.created_at,
    )