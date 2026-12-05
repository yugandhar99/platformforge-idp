# Stage 5 monitoring image security review

Local Linux amd64 verification on December 4, 2026 used Trivy 0.77.0 with vulnerability database timestamp 2026-12-04 19:09 UTC. The image scan covers OS and application packages and exits nonzero for HIGH or CRITICAL findings. Counts are findings per component, so a CVE can appear more than once. The full JSON reports are in the local, ignored `artifacts/stage5-security/` directory.

## Official images compared

| Image | Inspected digest | HIGH / CRITICAL |
| --- | --- | --- |
| Original PlatformForge runtime | `sha256:c95d8cc6c9c56be6470059e52b3ab6d1972219da7d6e4fdbe31eb4f0e1476766` | 0 / 0 |
| Prometheus 3.16.0 standard | `sha256:e04987641b57704f408e31f6373ba4138ecf27cb4a165d24aabb6c38fddd0f06` | 2 / 0 |
| Prometheus 3.16.0 distroless | `sha256:e8b8fb0e336fe0affce6f9ea347b11d24975465fd3ba8119420186679c3efd5f` | 2 / 0 |
| Prometheus 3.17.0-rc.0 distroless | `sha256:da26584adac20ff4bfbff6a8ccc73f4baf7f5651ae02ab76a7dd391d244e3a3a` | 0 / 0 |
| Grafana OSS 13.3.2 Alpine | `sha256:81556409ba48b2b922e0adb69a2511337d8ba7578f11962eefa6149a2d815101` | 23 / 0 |
| Grafana OSS 13.3.2 Ubuntu | `sha256:968928c8bc1fa005af703eb608676b5942241a7139848d981086ea83ed96e3c1` | 16 / 0 |

Prometheus listed 3.16.0 as stable and 3.17.0-rc.0 as a prerelease. Both stable image variants linked `golang.org/x/net` v0.61.0 into `prometheus` and `promtool`, yielding two HIGH findings for CVE-2026-78661. The fix starts at v0.62.0. The selected official distroless prerelease uses v0.63.0 and runs as UID 65532. Stage 5 pins its digest for the loopback lab. When a patched stable image becomes available, scan it and rerun the same tests before replacing the prerelease. [Prometheus downloads](https://prometheus.io/download/) · [Release candidate dependencies](https://raw.githubusercontent.com/prometheus/prometheus/v3.17.0-rc.0/go.mod)

Grafana Labs listed 13.3.2 as the latest release. Its official Ubuntu variant removed the seven Alpine package findings but retained all 16 core and plugin findings. The local Alpine derivative retains the pinned official Grafana core and Prometheus datasource. It upgrades the affected Alpine packages and removes eight unused bundled datasource backends from the runtime filesystem. The Compose profile disables plugin preinstallation and points Grafana to a separate plugin directory so plugins from the original local volume are excluded. [Grafana OSS download](https://grafana.com/grafana/download/13.3.2?edition=oss) · [Grafana plugin configuration](https://grafana.com/docs/grafana/latest/setup-grafana/configure-grafana/)

### Grafana baseline HIGH findings

| CVE | Affected component | Installed → fixed version | Local remediation |
| --- | --- | --- | --- |
| CVE-2026-140044 | `busybox`, `busybox-binsh`, `ssl_client` | 1.37.0-r31 → 1.37.0-r32 | Updated all three packages |
| CVE-2026-107494 | `libcrypto3`, `libssl3` | 3.5.9-r0 → 3.5.10-r0 | Updated both packages |
| CVE-2026-124709 | `libcrypto3`, `libssl3` | 3.5.9-r0 → 3.5.9-r2 | Both packages updated to 3.5.10-r0 |
| CVE-2026-78661 | `golang.org/x/net` in the PostgreSQL, Pyroscope, Jaeger, Loki, MSSQL, MySQL, OpenTSDB and Tempo backends | v0.58.0, v0.60.0 or v0.61.0 → v0.62.0 | Removed all eight backends |
| CVE-2026-78669 | `golang.org/x/net` and Go stdlib in the MySQL backend | v0.58.0 → v0.60.0 and v1.26.7 → v1.26.9 or v1.27.2 | Removed MySQL backend |
| CVE-2026-111943 | Go stdlib in the MySQL backend | v1.26.7 → v1.26.10 or v1.27.3 | Removed MySQL backend |
| CVE-2026-78667, CVE-2026-97031 | Go stdlib in the MySQL backend | v1.26.7 → v1.26.9 or v1.27.2 | Removed MySQL backend |
| CVE-2026-21728 | Tempo Go module in the Tempo backend | v1.5.1-0.20260910130453-bcfe9f230c1d → v2.8.4, v2.9.2 or v2.10.2 | Removed Tempo backend |
| CVE-2026-28377 | Tempo Go module in the Tempo backend | v1.5.1-0.20260910130453-bcfe9f230c1d → v2.10.3 | Removed Tempo backend |
| CVE-2026-137181 | OpenFGA linked into the Grafana server | v1.18.3 → v1.23.0 | Residual, see below |

### Final scans

| Image | Scanned digest | HIGH / CRITICAL |
| --- | --- | --- |
| `platformforge:stage5-local` | `sha256:450b6974d3a3ca0b2594452a9ee869ed6dcb8f98b87845b0267715f04260ab3b` | 0 / 0 |
| `prom/prometheus:v3.17.0-rc.0-distroless` | `sha256:da26584adac20ff4bfbff6a8ccc73f4baf7f5651ae02ab76a7dd391d244e3a3a` | 0 / 0 |
| `platformforge-grafana:13.3.2-local` | `sha256:8d8f0cb81e84fde7b3cb484c7725aa8f5d6ce487d008298ff1cb652f6f5f4415` | 1 / 0 |

**Residual HIGH — CVE-2026-137181.** Grafana’s server binary links OpenFGA v1.18.3. OpenFGA v1.23.0 fixes incorrect authorization decisions under certain evaluation timeouts or cancellations. Neither verified official Grafana 13.3.2 image contains that fix. Alpine package updates cannot replace the linked module. Keep Grafana on loopback with the private local admin secret and anonymous access and sign-ups disabled. Limit this lab to trusted local users and rescan a Grafana publisher build that incorporates the fix. These controls limit exposure while the Trivy gate continues to report the finding. [OpenFGA CVE advisory](https://access.redhat.com/security/cve/cve-2026-137181)

## Release signature coverage

The OpenSSL command-line verifier runs on the trusted local decision host. The Alpine HTTP runtime has no OpenSSL executable and skips the seven release-signature tests. The independent `release-signatures` GitHub Actions job explicitly requires the OpenSSL CLI and names the seven-test suite directly. Its local equivalent passed all seven, and the full host suite passed 41 tests. The final audit confirmed that this job and the other four jobs passed for main commit `be86d11`. Hosted image scanning covers the API. [Successful main run](https://github.com/yugandhar99/platformforge-idp/actions/runs/47466805849) The verifier, runtime scan gate, and source dependency scan gate retain their existing policies.

## Follow-up verification

The final Compose containers match the scanned digests. The API smoke test passed, Prometheus reported the scrape target UP, and Chromium rendered live series in all six provisioned Grafana panels. The original README screenshot is preserved, and the fresh verification screenshot is saved locally under `artifacts/stage5-security/`. The live outage drill completed `pending → firing → resolved`. The four offline alert scenarios, Terraform validation and 12 mock plans, and 34 Alpine runtime tests passed. The verifier also produced and verified signed evidence for the rebuilt application digest.
