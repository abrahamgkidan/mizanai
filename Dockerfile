# Build: docker build -t mizan .   Behind a TLS-inspecting proxy, add: --secret id=ca,src=ca.crt
FROM node:22-alpine AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN --mount=type=secret,id=ca NODE_EXTRA_CA_CERTS=$([ -f /run/secrets/ca ] && echo /run/secrets/ca) npm ci --no-audit --no-fund
COPY web/ ./
COPY src/mizan/fonts/ /build/src/mizan/fonts/
RUN npm run build

FROM ubuntu:24.04 AS wheels
RUN apt-get update -q && apt-get install -yq --no-install-recommends python3 python3-venv
WORKDIR /build
COPY requirements.lock ./
RUN --mount=type=secret,id=ca if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; \
    python3 -m venv /opt/mizan && /opt/mizan/bin/pip install --no-cache-dir --only-binary :all: --require-hashes -r requirements.lock
COPY pyproject.toml ./
COPY src/ src/
COPY --from=web /build/src/mizan/static src/mizan/static
RUN --mount=type=secret,id=ca if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; \
    /opt/mizan/bin/pip install --no-cache-dir --no-deps . && /opt/mizan/bin/pip uninstall -y pip

FROM ubuntu:24.04
RUN apt-get update -q && apt-get upgrade -yq && apt-get install -yq --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/* && useradd --no-create-home --uid 10001 mizan
COPY --from=wheels /opt/mizan /opt/mizan
ENV PATH=/opt/mizan/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
WORKDIR /work
ENTRYPOINT ["mizan"]
CMD ["serve", "--host", "0.0.0.0", "--workers", "3"]
