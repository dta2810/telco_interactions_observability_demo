"""Minimal FastAPI app for local development.

In your real app, you only need:
    from backend.routes import router as genie_router
    app.include_router(genie_router, prefix="/api/genie")

This file is just so `uvicorn backend.main:app` works out of the box.
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import router as genie_router

app = FastAPI(title="Genie API Integration — local")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(genie_router, prefix="/api/genie")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
