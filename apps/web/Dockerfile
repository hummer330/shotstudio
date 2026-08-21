# ShotStudio web image: Vite build served by nginx, which also proxies
# /api and /media to the api service so the SPA needs no hardcoded host.
# Build context must be the repo root (npm workspace + root lockfile):
#   docker build -f apps/web/Dockerfile .
FROM node:22-alpine AS build

WORKDIR /app

# Workspace manifests first so source changes don't bust the npm ci cache.
COPY package.json package-lock.json ./
COPY apps/web/package.json apps/web/
RUN npm ci

COPY apps/web apps/web
RUN npm run build:web

FROM nginx:alpine

COPY apps/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/apps/web/dist /usr/share/nginx/html

EXPOSE 80
