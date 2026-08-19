from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.incidents import router as incidents_router

app = FastAPI(title="AI Incident Commander")

# Local-dev-only CORS: the frontend (NEXT_PUBLIC_API_BASE_URL, default
# http://localhost:3000 -- see docker-compose.yml/.env.example) runs on a
# different origin/port than the backend. No credentials are used (no
# cookies/session auth exists in this project -- see docs/DECISIONS.md
# ADR-012), so a fixed localhost allowlist is enough; this is not a
# deployed, multi-tenant service.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.include_router(incidents_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
