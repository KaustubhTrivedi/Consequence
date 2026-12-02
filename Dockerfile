# Two images from one file: `api` (FastAPI + embedded Relate) and `web` (TanStack Start).
# Build them through docker-compose.yml.

# ---------- API ----------
# relate-db ships manylinux (glibc) wheels only, so the API uses a Debian-based image, not Alpine.
FROM python:3.13-slim AS api
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH"

# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/consequence ./src/consequence
RUN uv sync --frozen --no-dev

# The committed demo store, so it can be browsed without touching the repo's copy.
COPY data/hotel-crisis.rl /app/demo/hotel-crisis.rl

ENV CONSEQUENCE_STORE=/data/working.rl
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "consequence.api:app", "--factory", "--host", "0.0.0.0", "--port", "8000"]

# ---------- Web: dependencies (shared by dev and the production build) ----------
FROM node:22-slim AS web-deps
# package-lock.json is written by npm 12; the npm 10 bundled with node:22 reads it as out of sync.
RUN npm install -g npm@12.0.2
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

# ---------- Web: dev server (docker-compose.yml bind-mounts the source over /app) ----------
FROM web-deps AS web-dev
EXPOSE 3100
CMD ["npx", "vite", "dev", "--host", "0.0.0.0", "--port", "3100", "--strictPort"]

# ---------- Web: build ----------
FROM web-deps AS web-build
COPY . .
# The browser calls the API directly, and Vite compiles this URL into the client bundle.
ARG VITE_API_URL=http://localhost:8000
ENV VITE_API_URL=$VITE_API_URL
RUN npm run build

# ---------- Web: run ----------
FROM node:22-slim AS web
WORKDIR /app
ENV NODE_ENV=production HOST=0.0.0.0 PORT=3000
COPY --from=web-build /app/.output ./.output
EXPOSE 3000
CMD ["node", ".output/server/index.mjs"]
