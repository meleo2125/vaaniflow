# One image: the API (FastAPI) and the built web app. Build from the repo root:
#   docker build -t vaaniflow .
# The API finds packs/ and seed/ two levels above services/api, so the layout under /srv
# mirrors the repo.
FROM node:24-slim AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web ./
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
WORKDIR /srv/services/api
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY services/api/pyproject.toml services/api/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/api/app ./app
COPY packs /srv/packs
COPY seed /srv/seed
COPY contracts /srv/contracts
COPY docs/AGENT_PROMPT.md /srv/docs/AGENT_PROMPT.md
COPY --from=web /web/dist /srv/apps/web/dist
ENV PATH="/srv/services/api/.venv/bin:$PATH"
# Cloud Run sets PORT; default 8080 for local docker runs.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
