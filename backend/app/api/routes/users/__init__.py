"""The signed-in reader's API under /users/me, one router module per bounded context.

URLs are the same as before the split; each module owns one context's routes.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes.users import circulation, engagement, identity, members, notifications

# Each module declares the /users prefix itself, so route templates stay "/users/me/...".
router = APIRouter(tags=["users"])

for part in (identity, engagement, circulation, members, notifications):
    router.include_router(part.router)
