"""Router raiz de la version 1 del API."""

from fastapi import APIRouter

from app.infrastructure.api.v1 import (
    admin,
    auth,
    catalog,
    feature_flags,
    internal,
    leads,
    notifications,
    professionals,
    webhooks,
)

api_router = APIRouter()
api_router.include_router(admin.router)
api_router.include_router(auth.router)
api_router.include_router(catalog.router)
api_router.include_router(feature_flags.router)
api_router.include_router(internal.router)
api_router.include_router(leads.router)
api_router.include_router(notifications.router)
api_router.include_router(professionals.router)
api_router.include_router(webhooks.router)

__all__ = ["api_router"]
