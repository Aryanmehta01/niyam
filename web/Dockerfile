# syntax=docker/dockerfile:1
# Niyam web: Next.js standalone server. Build context is this directory (web/).
#
#   docker build --build-arg NEXT_PUBLIC_API_BASE=https://api.example.org -t niyam-web .
#
# NEXT_PUBLIC_API_BASE is inlined into the browser bundle at build time: changing it means rebuilding.

FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:22-alpine AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
ARG NEXT_PUBLIC_API_BASE=http://localhost:8000
ENV NEXT_PUBLIC_API_BASE=${NEXT_PUBLIC_API_BASE}
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-alpine AS run
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000
# The standalone server needs only its traced files, the static assets and public/ (which holds the samples).
COPY --from=build --chown=1001:1001 /app/.next/standalone ./
COPY --from=build --chown=1001:1001 /app/.next/static ./.next/static
COPY --from=build --chown=1001:1001 /app/public ./public
# Numeric, non-root.
USER 1001:1001
EXPOSE 3000
CMD ["node", "server.js"]
