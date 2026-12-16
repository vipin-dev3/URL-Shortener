"""API v1 router aggregator."""

from fastapi import APIRouter

from app.api.v1.analytics import router as analytics_router
from app.api.v1.urls import router as urls_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(urls_router)
api_v1_router.include_router(analytics_router)
