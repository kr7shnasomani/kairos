# syntax=docker/dockerfile:1
# =============================================================================
# The API with OPA, and the Go connector, as AWS Lambda zip files (docs/DEPLOY.md § 18).
# Built and checked by tools/lambda_package.sh, uploaded by tools/lambda_deploy.sh.
#   api.zip            api, workers, workflows, the OPA policy and run.sh
#   connector.zip      the connector's program and its sample assets
#   layer-native.zip   the large compiled libraries   } split because Lambda refuses a direct
#   layer-python.zip   every other library            } upload over 50 MB
#   layer-opa.zip      OPA
#   layer-adapter.zip  the AWS Lambda Web Adapter, used by both functions
# =============================================================================

FROM openpolicyagent/opa:0.65.0-static@sha256:cffd2be0a8bd0804964a41441bc45978956917371b7819c2651231d708fad5b2 AS opa
FROM public.ecr.aws/awsguru/aws-lambda-adapter:1.1.0@sha256:17cfd08eff1dfea3f6a9a1e9c65fdac80aa4919b6085e746615530f43f57d2f1 AS adapter

# ---- connector: same toolchain image as backend/connectors/Dockerfile ----
FROM golang:1.27-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS connector
WORKDIR /app
# hadolint ignore=DL3022
COPY --from=connectors . .
# Lambda runs the file named `bootstrap`.
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/bootstrap ./cmd/connector && cp -r fixtures /out/

# ---- builder: Lambda's own image, so every library matches the machine it will run on ----
FROM public.ecr.aws/lambda/python:3.15@sha256:cb07232b2c06ad9e488d0f14b1837fc4c86151e5d5b6f215c7c0eecfa58c4811 AS builder

# hadolint ignore=DL3041
RUN dnf install -y binutils findutils zip && dnf clean all

WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: --target python -r requirements.txt

# Left out: the test tools, the PDF library (documents.py falls back to the worker's page count), grpc's
# code generator, awscrt (botocore needs it only for a laptop's `aws login`), and botocore's description of every AWS service but the three the API uses (api/dsql.py, api/s3_storage.py, api/cognito.py).
# Then compiled files only, because Lambda's disk is read-only: without them every cold start would
# compile every library again.
# hadolint ignore=DL3003
RUN cd python \
    && rm -rf bin _pytest pytest pytest_* pymupdf* fitz* grpc_tools awscrt* _awscrt* setuptools pkg_resources _distutils_hack \
    && find botocore/data -mindepth 1 -maxdepth 1 -type d ! -name dsql ! -name s3 ! -name cognito-idp -exec rm -rf {} + \
    && find . -type d -name tests -prune -exec rm -rf {} + \
    && find . -name __pycache__ -prune -exec rm -rf {} + \
    && find . -name '*.so*' -type f -exec strip --strip-unneeded {} + \
    && python -m compileall -q -b . && find . -name '*.py' -delete

COPY --from=opa /opa opa/bin/opa
COPY --from=adapter /lambda-adapter adapter/extensions/lambda-adapter
# `lambda` and `policies` are build contexts given on the command line, not stages.
# hadolint ignore=DL3022
COPY --from=lambda bootstrap adapter/bootstrap
RUN strip opa/bin/opa && chmod -R 755 opa adapter
COPY --from=connector /out connector

COPY api function/api
COPY workers function/workers
COPY workflows function/workflows
# hadolint ignore=DL3022
COPY --from=policies . function/policies
# hadolint ignore=DL3022
COPY --from=lambda run.sh function/run.sh
RUN python -m compileall -q --invalidation-mode unchecked-hash function && chmod -R a+rX function && chmod 755 function/run.sh

# hadolint ignore=DL3003,DL4006
RUN mkdir -p native/python /out \
    && for lib in temporalio grpc PIL pillow.libs cryptography; do mv "python/$lib" native/python/; done \
    && (cd native && zip -qry9 /out/layer-native.zip python) \
    && zip -qry9 /out/layer-python.zip python \
    && (cd opa && zip -qry9 /out/layer-opa.zip .) \
    && (cd adapter && zip -qry9 /out/layer-adapter.zip .) \
    && (cd function && zip -qry9 /out/api.zip .) \
    && (cd connector && zip -qry9 /out/connector.zip .) \
    && du -sb --total native python opa adapter function | tail -1 | cut -f1 > /out/unzipped-bytes

# ---- check: the zips laid out as Lambda lays them out, on Lambda's image ----
FROM public.ecr.aws/lambda/python:3.15@sha256:cb07232b2c06ad9e488d0f14b1837fc4c86151e5d5b6f215c7c0eecfa58c4811 AS check
COPY --from=builder /build/native/python /opt/python
COPY --from=builder /build/python /opt/python
COPY --from=builder /build/opa /opt
COPY --from=builder /build/adapter /opt
COPY --from=builder /build/function /var/task
CMD ["run.sh"]

FROM public.ecr.aws/lambda/provided:al2023@sha256:812a46d01b5e98d741e0bef442cd8600bc7b94e6f25dc393c68cc51e2465c050 AS check-connector
COPY --from=builder /build/adapter /opt
COPY --from=builder /build/connector /var/task
WORKDIR /var/task
ENTRYPOINT ["/usr/local/bin/aws-lambda-rie", "/var/task/bootstrap"]

# ---- the files themselves (docker build --output) ----
FROM scratch AS zips
COPY --from=builder /out /
