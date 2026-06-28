# Agent Notes

ShotStudio is a browser-based AI video production studio.

Use this architecture unless the product direction changes:

- Frontend: Vite + React in `apps/web`
- Backend: FastAPI in `apps/api`
- Database: Postgres through Docker Compose for local development
- Future worker: `apps/worker`

Keep provider integrations behind interfaces. Do not couple workflows directly to a single video model or publishing platform.

