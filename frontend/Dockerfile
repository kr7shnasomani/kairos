# syntax=docker/dockerfile:1
# =============================================================================
# Kairos Frontend — multi-stage build (Next.js 16 / React 19)
#   deps     → install node_modules once (shared by dev + builder)
#   dev      → hot-reload dev server (selected by docker-compose.override.yml)
#   source   → code and build settings, shared by the two builds below
#   builder  → produces the standalone production bundle (next build)
#   amplify  → the live site's files, for AWS Amplify (tools/deploy_frontend.sh)
#   runner   → minimal production image, non-root (default / AWS)
# Requires `output: "standalone"` in next.config.ts.
# =============================================================================

# ---- deps -----------------------------------------------------------------
FROM node:24-alpine@sha256:116b800c3754b440ee0aa3ed2f20f5bf3d99a554bfd9adeea09ea8017f6e85f5 AS deps
WORKDIR /app
COPY package.json package-lock.json .npmrc ./
RUN npm ci

# ---- dev (local hot-reload) ----------------------------------------------
FROM node:24-alpine@sha256:116b800c3754b440ee0aa3ed2f20f5bf3d99a554bfd9adeea09ea8017f6e85f5 AS dev
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
EXPOSE 3000
CMD ["npm", "run", "dev"]

# ---- source (code + build settings, shared by builder and amplify) ---------
FROM node:24-alpine@sha256:116b800c3754b440ee0aa3ed2f20f5bf3d99a554bfd9adeea09ea8017f6e85f5 AS source
ENV NEXT_TELEMETRY_DISABLED=1
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL}
# Baked in at build time like the API URL: strict auth turns a 401 into a forced re-login.
ARG NEXT_PUBLIC_STORAGE_URL=
ENV NEXT_PUBLIC_STORAGE_URL=${NEXT_PUBLIC_STORAGE_URL}

ARG NEXT_PUBLIC_AUTH_STRICT=false
ENV NEXT_PUBLIC_AUTH_STRICT=${NEXT_PUBLIC_AUTH_STRICT}
# Google Analytics measurement id for the landing page. Empty = no counting.
ARG NEXT_PUBLIC_GA_ID=
ENV NEXT_PUBLIC_GA_ID=${NEXT_PUBLIC_GA_ID}
# Read-only demo login (public by design). Both empty = no demo button on the login page.
ARG NEXT_PUBLIC_DEMO_EMAIL=
ARG NEXT_PUBLIC_DEMO_PASSWORD=
ENV NEXT_PUBLIC_DEMO_EMAIL=${NEXT_PUBLIC_DEMO_EMAIL}
ENV NEXT_PUBLIC_DEMO_PASSWORD=${NEXT_PUBLIC_DEMO_PASSWORD}
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# ---- builder (production compile) ----------------------------------------
FROM source AS builder
RUN npm run build

# ---- amplify (the live site: what tools/deploy_frontend.sh uploads to AWS Amplify) ---------
# `docs` is a named build context: the public /docs pages are built from the repo's docs/ folder.
FROM source AS amplify-build
ENV KAIROS_DOCS_DIR=/docs
COPY --from=docs . /docs
# Amplify resizes images itself, so sharp is never called, and nothing reads the server's source maps.
# Leaving both out takes the upload from 36 MB to 14 MB; the AWS CLI gives up on an upload after about 14 seconds.
RUN npx --no-install adapter-nextjs build \
    && rm -rf .amplify/compute/default/node_modules/@img \
    && find .amplify -name '*.map' -delete \
    && node amplify-fixes.mjs

FROM scratch AS amplify
COPY --from=amplify-build /app/.amplify /

# ---- runner (minimal production image) -----------------------------------
FROM node:24-alpine@sha256:116b800c3754b440ee0aa3ed2f20f5bf3d99a554bfd9adeea09ea8017f6e85f5 AS runner
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
WORKDIR /app

RUN addgroup --system --gid 1001 nodejs \
    && adduser --system --uid 1001 --ingroup nodejs nextjs

# Standalone output bundles a minimal node_modules + server.js.
COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs
EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD wget -q --spider http://localhost:3000 || exit 1

CMD ["node", "server.js"]
