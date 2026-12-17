from app.models import hooks as _hooks  # noqa: F401  (registers the uuid/updatedAt before_flush hook)
from app.models.schema import Base

__all__ = ["Base"]
