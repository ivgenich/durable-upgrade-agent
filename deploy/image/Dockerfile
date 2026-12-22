# The ddra-serve service image (ddra-admin and ddra-alert are in it too). Build from the repository root:
#   docker build -f deploy/image/Dockerfile -t ddra:local .
# No secret is in the image. At run time: the App key, the API key, the database URL and the webhook secret as
# mounted files (DDRA_GITHUB_PRIVATE_KEY_PATH and the `*_FILE` settings), and for a remote sandbox engine the Docker
# client certificates as a mounted folder (DOCKER_CERT_PATH). See deploy/compose/README.md.
# Pins: `docker buildx imagetools inspect <image>:<tag>` and copy the top-level Digest (2026-12-17).
# No `# syntax=` line: it would fetch a frontend image by tag, and the one built into BuildKit does all this file needs.

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv
FROM docker:29.10.2-cli@sha256:cc8dfc3346c62e18fef4a763004e6a4a09edbe23c2796b5a531bc416fea27439 AS docker-cli

FROM python:3.14.11-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Dependencies before the code, so a code change does not reinstall them.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
# Not editable: the venv holds the package, so the source tree is not copied into the final image.
RUN uv sync --locked --no-dev --no-editable \
 && rm /app/.venv/bin/ddra-mac  # the Mac's launchd tool; its modules stay, ddra-alert reuses its checks

FROM python:3.14.11-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
# The sandbox is driven through the docker CLI (and buildx, for the Python check images). No daemon in here.
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-buildx /usr/local/libexec/docker/cli-plugins/docker-buildx
RUN groupadd --system --gid 10100 ddra \
 && useradd --system --uid 10100 --gid ddra --home-dir /var/lib/ddra --shell /usr/sbin/nologin ddra \
 && install -d -o ddra -g ddra -m 0700 /var/lib/ddra /var/lib/ddra/work /exports
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    HOME=/var/lib/ddra \
    DDRA_WORK_DIR=/var/lib/ddra/work \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER 10100:10100
WORKDIR /var/lib/ddra
EXPOSE 8000
# Liveness: /healthz's own checks without the sandbox engine (src/ddra/app/liveness.py says why).
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 CMD ["python", "-m", "ddra.app.liveness"]
# 0.0.0.0 inside the container only: publish the port on the host's 127.0.0.1 (deploy/compose/compose.yaml).
CMD ["ddra-serve", "--host", "0.0.0.0", "--port", "8000"]
