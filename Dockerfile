FROM docker.io/library/python:3.14.10-alpine3.24@sha256:5862d971d1f0ae26b258cefa4e893556b1d3aba81bd2ff30888704ad378bab67 AS base

# apk verifies packages using Alpine's trusted keys and the base's v3.24 repositories.
RUN apk add --no-cache \
    'busybox>=1.37.0-r32' 'busybox-binsh>=1.37.0-r32' 'ssl_client>=1.37.0-r32' \
    'libcrypto3>=3.5.10-r0' 'libssl3>=3.5.10-r0'

FROM base AS dependencies
WORKDIR /build
COPY requirements.txt .
# pip 26.3 includes fixed MessagePack and urllib3. Its vendored setuptools stays build-only.
RUN printf '%s\n' 'pip==26.3 --hash=sha256:f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13' > /tmp/pip-requirement.txt \
    && python -m pip --isolated install --disable-pip-version-check \
        --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/pip-requirement.txt \
    && rm /tmp/pip-requirement.txt \
    && python -m venv --without-pip /opt/venv \
    && python -m pip --isolated --python /opt/venv install --disable-pip-version-check \
        --no-cache-dir --require-hashes --only-binary=:all: -r requirements.txt \
    && python -m pip --isolated --python /opt/venv check

FROM base AS runtime
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
# Keep pip's vendored dependencies and the ensurepip bootstrap wheel out of the runtime.
RUN python -m pip --isolated uninstall --yes pip \
    && rm -f /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.14 \
    && rm -rf /usr/local/lib/python3.14/ensurepip \
    && addgroup -g 10001 platformforge \
    && adduser -D -H -u 10001 -G platformforge -s /sbin/nologin platformforge
COPY --from=dependencies /opt/venv /opt/venv
COPY platformforge/ ./platformforge/
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "from urllib.request import ProxyHandler, build_opener; build_opener(ProxyHandler({})).open('http://127.0.0.1:8000/readyz', timeout=2).close()"]
CMD ["python", "-m", "uvicorn", "platformforge.main:app", "--host", "0.0.0.0", "--port", "8000", "--lifespan", "on", "--no-access-log", "--no-proxy-headers", "--no-server-header"]
