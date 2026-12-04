#!/usr/bin/env bash
set -euo pipefail

destination=${1:?Provide the directory for the Trivy binary}
version=0.77.0
case "$(uname -sm)" in
    'Linux x86_64')
        arch=64bit
        checksum=c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6
        ;;
    'Linux aarch64')
        arch=ARM64
        checksum=fd74c0251b136a68532f1cdbe38c3a52c2da1b4f11b0b81f643babfbc36ca595
        ;;
    *) printf 'Unsupported Trivy platform\n' >&2; exit 1 ;;
esac

archive=$(mktemp)
trap 'rm -f "$archive"' EXIT
curl -q --fail --silent --show-error --location --proto '=https' \
    --connect-timeout 10 --max-time 120 --retry 2 \
    "https://github.com/aquasecurity/trivy/releases/download/v${version}/trivy_${version}_Linux-${arch}.tar.gz" \
    --output "$archive"
printf '%s  %s\n' "$checksum" "$archive" | sha256sum --check --status
mkdir -p "$destination"
tar -xzf "$archive" -C "$destination" trivy
