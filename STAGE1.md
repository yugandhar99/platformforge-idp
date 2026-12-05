# Stage 1 security verification

On December 4, 2026, the amd64 Alpine candidate `platformforge:stage1-alpine` built successfully on Ubuntu and passed `scripts/smoke.sh platformforge:stage1-alpine`. The smoke test checks the readiness health check, catalog endpoints, validation responses, and runtime UID/GID 10001 under a read-only filesystem with capabilities dropped.

## Trivy 0.77.0 results

| Scan target | HIGH | CRITICAL | Local report |
| --- | ---: | ---: | --- |
| Original Debian application image | 59 | 0 | `artifacts/security/stage1.json` |
| Original Python Alpine base image | 12 | 0 | `artifacts/security/alpine-base.json` |
| Complete Alpine application image | 0 | 0 | `artifacts/security/stage1-alpine.json` |

The complete Alpine report covers both OS and Python packages. It records image digest `sha256:ec3b04b4bd63ca83f7a1831a14c9b97ae624145d75b484c61c18fbe26b5ece47`. The reports are local artifacts. The source scan of `requirements.txt` separately reported zero vulnerabilities across all severities.

## Promoted configuration

- The default [Dockerfile](Dockerfile) is byte-for-byte identical to the tested Alpine candidate. The original Debian recipe is preserved in [Dockerfile.debian](Dockerfile.debian).
- The image uses digest-pinned official Python 3.14.10 on Alpine 3.24. Alpine's signed repositories provide BusyBox, `busybox-binsh`, and `ssl_client` at `1.37.0-r32` or newer, and `libcrypto3` and `libssl3` at `3.5.10-r0` or newer. [Official Python image metadata](https://github.com/docker-library/repo-info/blob/master/repos/python/remote/3.14.10-alpine3.24.md), [Alpine package repository](https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/)
- The build uses hash-pinned pip 26.3, with MessagePack 1.2.4 and urllib3 2.8.0. pip still vendors setuptools 70.3.0 in the build stage. The runtime removes pip and the bundled `ensurepip` installer. Application dependencies install from hash-locked wheels. [pip 26.3 vendored dependencies](https://github.com/pypa/pip/blob/26.3/src/pip/_vendor/vendor.txt)
- GitHub Actions builds the default image and uses the same local tag for the in-container unit tests, smoke test, and HIGH/CRITICAL Trivy gate. The source dependency gate still checks all severities.

## Remaining verification

All five Python unit tests passed in the workspace virtual environment. Docker socket access was denied in the promotion session, so the default-tag build, in-container unit tests, repeat smoke test, and repeat image scan could not be verified there. The earlier Ubuntu build, smoke test, and complete-image scan cover the same Dockerfile contents. The final audit confirmed that the later main workflow passed all five jobs, including the default Alpine build, runtime tests, smoke test, and image scan. [Successful main run](https://github.com/yugandhar99/platformforge-idp/actions/runs/47466805849) · [Reproduction commands](STAGE4.md#verification)

The counts reflect the scanned amd64 image and the vulnerability database available on December 4. Alpine repository updates and new advisories can change the result. Record a fresh scan for any image digest submitted for release approval.
