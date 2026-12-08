from fastapi import APIRouter

from app.api.routes import events, hazards, health, map, research, sources

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(map.router)
api_router.include_router(events.router)
api_router.include_router(hazards.router)
api_router.include_router(research.router)
api_router.include_router(sources.router)
