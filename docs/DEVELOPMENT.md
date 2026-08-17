# DEVELOPMENT.md — AI Incident Commander

**Status: Milestone 1 complete.** A Docker Compose stack (Postgres, Redis, a FastAPI
backend skeleton, a Next.js frontend skeleton) exists and has been verified to build
and run end to end. No application logic exists yet — see `docs/ROADMAP.md` for what
Milestone 2 onward adds.

---

## Prerequisites

Confirmed available in the current dev environment:

- Python 3.11.9
- Node.js 24.15.0
- Docker 29.6.1
- Git 2.53.0

## Python virtual environment (`.venv`)

The backend uses an isolated virtual environment at the repo root, created with
Python's standard `venv` module. **Never install Python packages globally** — always
activate `.venv` first, or invoke `.venv`'s `python`/`pip` explicitly.

`.venv/` is listed in `.gitignore` and must never be committed.

### Creating it (already done for this repo, shown for reference / recreation)

```powershell
python -m venv .venv
```

### Activating it on Windows

**PowerShell** (the default shell in this environment):

```powershell
.venv\Scripts\Activate.ps1
```

If PowerShell blocks the script with an execution-policy error, run this once for your
user (does not require admin rights) and then retry activation:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

**Command Prompt (cmd.exe):**

```cmd
.venv\Scripts\activate.bat
```

**Git Bash / POSIX shell on Windows:**

```bash
source .venv/Scripts/activate
```

Once activated, the prompt is prefixed with `(.venv)`, and `python`/`pip` resolve to
the venv's copies. Deactivate with:

```powershell
deactivate
```

### Installing dependencies (from Milestone 1 onward)

Once `backend/requirements.txt` (or `pyproject.toml`) exists:

```powershell
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend\requirements.txt
```

Always install with the venv active (or via `.venv\Scripts\python.exe -m pip install
...` without activating) so dependencies stay isolated to this project and never touch
the system/global Python installation.

### Verifying isolation

```powershell
.venv\Scripts\python.exe -m pip list
```

Right after creation this should show only `pip` and `setuptools`. If you ever see
packages you didn't intend to install here, or a `python --version` outside an
activated venv is being used for project work, stop and re-check activation before
continuing.

---

## Environment variables

Copy `.env.example` to `.env` at the repo root and fill in real values. `.env` is
gitignored and must never be committed — only `.env.example` (placeholder values) is
tracked.

```powershell
Copy-Item .env.example .env
```

`GEMINI_API_KEY` is not required until Milestone 4 and can be left blank for now.

---

## Running everything with Docker Compose

```powershell
docker compose up -d --build
```

This builds and starts four containers:

| Service | Port (host) | What it is |
|---|---|---|
| `postgres` | 5432 | `pgvector/pgvector:pg16` — Postgres 16 with the pgvector extension available (not yet enabled/used until Milestone 2) |
| `redis` | 6379 | Redis 7 |
| `backend` | 8000 | FastAPI skeleton, `GET /health` only |
| `frontend` | 3000 | Next.js skeleton, one placeholder page |

Verify it's up:

```powershell
curl http://localhost:8000/health   # {"status":"ok"}
curl http://localhost:3000/         # 200, placeholder page
docker compose exec postgres pg_isready -U incident_commander
docker compose exec redis redis-cli ping   # PONG
```

Stop and remove containers:

```powershell
docker compose down
```

(Data in the `postgres_data` named volume survives `down`; use `docker compose down -v`
to also discard it — there is nothing of value in it yet at this milestone.)

**Troubleshooting:** if `docker compose up` fails with a port-binding error like
`ports are not available: ... bind: Only one usage of each socket address ...`, another
process on the host is already using that port (commonly a `next dev`/`uvicorn`
process left running from local, non-Docker development — see below). Find and stop it
first (on Windows: `Get-NetTCPConnection -LocalPort <port>` to find the owning process
ID, then `Stop-Process -Id <id>`), then retry.

---

## Running the backend locally without Docker (faster iteration)

```powershell
.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements-dev.txt
cd backend
uvicorn app.main:app --reload
```

`requirements-dev.txt` includes `requirements.txt` plus `pytest`/`httpx` for testing.
For a container-only install, use `requirements.txt` alone.

Run tests:

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest -v
```

---

## Running the frontend locally without Docker

```powershell
cd frontend
npm install
npm run dev      # http://localhost:3000
npm run build    # production build + type check
```

Node 18.18+ is required by Next.js 14; this environment has Node 24, which works.

---

## Known issues

- `frontend`'s pinned Next.js version (14.2.35, the latest 14.x patch) still carries a
  handful of `npm audit`-flagged high-severity advisories that are only fixed by
  upgrading to Next 15/16 — a major version bump requiring a React 19 upgrade and
  compatibility review. Not fixed in Milestone 1 because it's a stack-affecting change
  beyond this milestone's scope (see `CLAUDE.md` Change Control) and this is a
  local-only dev skeleton, not a deployed service. Track as a follow-up decision, not
  a bug to silently fix.
