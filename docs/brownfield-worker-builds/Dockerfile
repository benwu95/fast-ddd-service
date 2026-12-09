FROM ghcr.io/astral-sh/uv:0.13.1@sha256:4a1f3666816dafadd20ceb71eac9a7d56d7ef30279f7d64048519ab901ada336 AS uv
FROM python:3.13.12@sha256:6f40ba3065cb48d5bdf25c2ca3bee237000796a22b08c406e702a8e7d4a50594 AS build
COPY --from=uv /uv /bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_NO_CACHE=1
WORKDIR /service
COPY pyproject.toml uv.lock ./

FROM build AS api-build
RUN uv lock --check && uv sync --frozen --no-dev --no-editable \
    && uv pip check --python .venv/bin/python

FROM build AS worker-build
RUN uv lock --check && uv sync --frozen --no-dev --group worker --no-editable \
    && uv pip check --python .venv/bin/python

FROM build AS worker-assets
ARG TARGETARCH
COPY external.sha256 /checksums
COPY --from=attachments / /attachments/
RUN --network=none cd /attachments \
    && sha256sum --check --strict /checksums \
    && install -Dm0755 "jq-linux-${TARGETARCH}" /staged/bin/jq \
    && dpkg-deb --extract fonts-dejavu-core_2.37-8_all.deb /tmp/dejavu \
    && install -Dm0644 /tmp/dejavu/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf /staged/share/fonts/DejaVuSans.ttf \
    && install -Dm0644 /tmp/dejavu/usr/share/doc/fonts-dejavu-core/copyright /staged/share/doc/dejavu-copyright

FROM python:3.13.12-slim@sha256:f1927c75e81efd1e091dbd64b6c0ecaa5630b38635a3d1c04034ac636e1f94c8 AS runtime
WORKDIR /service
ENV PATH="/service/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN useradd --system --no-create-home service
COPY runtime_state.py ./
USER service

FROM runtime AS api
COPY --from=api-build /service/.venv ./.venv
COPY api.py ./
HEALTHCHECK --interval=2s --timeout=3s --retries=5 CMD ["python", "-m", "runtime_state", "8080"]
CMD ["python", "-m", "api"]

FROM runtime AS worker
COPY --from=worker-build /service/.venv ./.venv
COPY --from=worker-assets /staged/ /usr/local/
COPY worker.py fixture.json ./
HEALTHCHECK --interval=2s --timeout=3s --retries=5 CMD ["python", "-m", "runtime_state", "8081"]
CMD ["python", "-m", "worker"]
