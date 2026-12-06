FROM docker.io/grafana/grafana:13.3.2@sha256:81556409ba48b2b922e0adb69a2511337d8ba7578f11962eefa6149a2d815101 

USER root
# Apply Alpine v3.24 fixes and remove bundled backends unused by this Prometheus-only stack.
RUN apk add --no-cache \
        'busybox>=1.37.0-r32' 'busybox-binsh>=1.37.0-r32' 'ssl_client>=1.37.0-r32' \
        'libcrypto3>=3.5.10-r0' 'libssl3>=3.5.10-r0' \
    && cd /usr/share/grafana/data/plugins-bundled \
    && rm -rf grafana-postgresql-datasource grafana-pyroscope-datasource jaeger loki mssql mysql opentsdb tempo
USER 472
