# Dedicated Base ODS/DWD build runtime. The image carries only the fixed
# interpreter/tool/dependency layer; source, inputs, outputs and credentials
# are bind-mounted by the job and never copied into the image.
ARG BASE_IMAGE=python:3.10-slim-bookworm@sha256:5be5aaecb962a41567bc8041f1e9e3432cb085b037fe057f9a562630b2e4b370
FROM ${BASE_IMAGE}

ARG BASE_IMAGE
ARG IMAGE_REVISION=unknown
ARG DEBIAN_SNAPSHOT=20261129T000000Z
ARG APT_GIT_VERSION=1:2.39.5-0+deb12u3
ARG APT_ZSTD_VERSION=1.5.4+dfsg2-5+deb12u1

LABEL org.opencontainers.image.source="https://github.com/rv198-star/Quanthus" \
      org.opencontainers.image.revision="${IMAGE_REVISION}" \
      org.opencontainers.image.base.name="${BASE_IMAGE}" \
      org.opencontainers.image.title="quanthus-base-build" \
      org.opencontainers.image.description="Offline Quanthus Base ODS/DWD build runtime"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONTZPATH= \
    PYTHONPATH=/workspace/src:/workspace \
    HOME=/tmp \
    TZ=Asia/Shanghai

COPY ops/data/base-build-runtime.lock /build/base-build-runtime.x86_64.lock
COPY ops/data/base-build-runtime.arm64.lock /build/base-build-runtime.arm64.lock
COPY ops/data/base-build-environment.v1.json /opt/quanthus-base-build/environment/base-build-environment.v1.json
COPY ops/data/base-build-environment.arm64.v1.json /opt/quanthus-base-build/environment/base-build-environment.arm64.v1.json

RUN set -eu; \
    image_arch="$(dpkg --print-architecture)"; \
    case "$image_arch" in \
      amd64) runtime_lock=base-build-runtime.x86_64.lock ;; \
      arm64) runtime_lock=base-build-runtime.arm64.lock ;; \
      *) echo "unsupported dpkg architecture: $image_arch" >&2; exit 1 ;; \
    esac; \
    printf "%s\n" \
      "Types: deb" \
      "URIs: https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}" \
      "Suites: bookworm bookworm-updates" \
      "Components: main" \
      "Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg" \
      "" \
      "Types: deb" \
      "URIs: https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}" \
      "Suites: bookworm-security" \
      "Components: main" \
      "Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg" \
      > /etc/apt/sources.list.d/debian-snapshot.sources; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then mv /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list.d/debian.sources.disabled; fi; \
    apt-get -o Acquire::Check-Valid-Until=false update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      "git=${APT_GIT_VERSION}" \
      "zstd=${APT_ZSTD_VERSION}"; \
    rm -rf /var/lib/apt/lists/* /etc/apt/sources.list.d/debian-snapshot.sources; \
    if [ -f /etc/apt/sources.list.d/debian.sources.disabled ]; then mv /etc/apt/sources.list.d/debian.sources.disabled /etc/apt/sources.list.d/debian.sources; fi; \
    mkdir -p /opt/quanthus-base-build/wheelhouse; \
    python -m pip download \
      --no-deps \
      --only-binary=:all: \
      --require-hashes \
      --disable-pip-version-check \
      --no-cache-dir \
      --dest /opt/quanthus-base-build/wheelhouse \
      --requirement "/build/${runtime_lock}"; \
    python -m pip install \
      --no-index \
      --no-deps \
      --only-binary=:all: \
      --require-hashes \
      --disable-pip-version-check \
      --no-cache-dir \
      --find-links=/opt/quanthus-base-build/wheelhouse \
      --prefix=/usr/local \
      --requirement "/build/${runtime_lock}"; \
    rm -rf /build; \
    groupadd --gid 995 quanthus-base-build; \
    useradd --uid 995 --gid 995 --home-dir /tmp --shell /usr/sbin/nologin quanthus-base-build; \
    python -c "import duckdb, pyarrow, zoneinfo; from datetime import datetime; from decimal import Decimal; assert duckdb.__version__ == '1.5.6'; assert pyarrow.__version__ == '23.0.1'; value = Decimal('123456789.1234567890'); table = pyarrow.table({'value': pyarrow.array([value], type=pyarrow.decimal128(38, 10))}); connection = duckdb.connect(); connection.register('probe', table); assert connection.execute('SELECT value FROM probe').fetchone()[0] == value; connection.close(); assert datetime(2026, 10, 31, tzinfo=zoneinfo.ZoneInfo('Asia/Shanghai')).utcoffset().total_seconds() == 28800"; \
    git --version; \
    zstd --version; \
    chmod -R a=rX /opt/quanthus-base-build; \
    python -m pip check

USER 995:995
WORKDIR /workspace
ENTRYPOINT ["python", "-m", "quanthus.pipelines.securities_warehouse.base_build"]

