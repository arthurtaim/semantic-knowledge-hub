# syntax=docker/dockerfile:1
# Build context: repository root (see docker-compose.yml).
FROM node:22-alpine AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# Build profile: `--build-arg VITE_SKH_EXT_TRACKER_SYNC=off` leaves the optional Tracker Sync extension out of the bundle.
ARG VITE_SKH_EXT_TRACKER_SYNC
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html
EXPOSE 8080
