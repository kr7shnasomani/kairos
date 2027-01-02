# One container for the editor: every package the code imports, in all three languages. It runs nothing of Kairos.
# Needs the backend image first: docker compose build kairos-backend-api
FROM kairos-backend:local

USER root
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends git make && rm -rf /var/lib/apt/lists/*

COPY --from=node:24@sha256:6449e19d8184d84062525b6a7524def03146c2cb04a7f08b076680d0e8e4240a /usr/local/bin/node /usr/local/bin/node
COPY --from=node:24@sha256:6449e19d8184d84062525b6a7524def03146c2cb04a7f08b076680d0e8e4240a /usr/local/lib/node_modules /usr/local/lib/node_modules
COPY --from=golang:1.26@sha256:98dc4a39d88634c37cc1565446b1d092147901a8bfee448ebb7c8b361c0216a1 /usr/local/go /usr/local/go
ENV PATH="/workspaces/node_modules/.bin:/usr/local/go/bin:/root/go/bin:$PATH"

# One folder above the project: Node looks upwards for packages, so the laptop's folder stays without node_modules.
WORKDIR /workspaces
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && npm ci && rm package.json package-lock.json .npmrc

COPY backend/connectors/go.mod backend/connectors/go.sum /tmp/go/
RUN cd /tmp/go && go mod download && rm -r /tmp/go
