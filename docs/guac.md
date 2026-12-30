# GUAC Supply Chain Knowledge Graph Analysis (Optional)

This template includes an optional GitHub Actions workflow at
[`.github/workflows/guac-analysis.yml`](../.github/workflows/guac-analysis.yml)
for generating an SBOM and optionally ingesting it into
[GUAC (Graph for Understanding Artifact Composition)](https://github.com/guacsec/guac).

## How it fits with existing checks

Existing workflows (`osv-scanner`, `dependency-review-action`, `scorecard`,
`codeql`, `gitleaks`) check individual signals in isolation. GUAC connects
SBOMs, packages, vulnerabilities, licenses, and attestations in a queryable
knowledge graph across artifacts and repositories.

This layer is **opt-in**: the workflow runs only on `workflow_dispatch` or
`workflow_call`, and skips ingestion unless `GUAC_GQL_ADDR` is configured.

## Enable in a repository created from this template

1. Run the workflow manually from **Actions → GUAC Supply Chain Analysis → Run workflow**.
   - Without any configuration, it generates and validates an SPDX JSON (or
     CycloneDX JSON) SBOM and uploads it as the `guac-sbom` workflow artifact
     for 14 days.
2. To ingest SBOMs into a GUAC instance, set these **Repository variables**
   under **Settings → Secrets and variables → Actions → Variables**:
   - `GUAC_GQL_ADDR` (required for ingestion): final HTTPS GUAC GraphQL
     endpoint, e.g. `https://guac.example.org/query`. When
     `GUAC_HEADER_CONTENT` is set, the workflow rejects non-`https://`
     addresses, and the endpoint **must not redirect** (see security notes
     below). Unauthenticated local `http://` endpoints remain supported.
   - `GUAC_CSUB_ADDR` (optional): collector-subscriber address, e.g.
     `guac-csub.example.org:2782`.
   - `GUAC_CSUB_TLS` (optional): set to `true` to enable TLS for `collectsub`.
3. If your GUAC endpoint requires authentication headers, add the
   **Repository secret** `GUAC_HEADER_CONTENT` using RFC 822 header lines
   (parsed by GUAC's `--header-file`), for example:
   ```text
   Authorization: Bearer <token>
   ```
   Use a token **narrowly scoped** to that GUAC endpoint. The workflow writes
   it to a temporary `0600` file and removes it in an `always()` cleanup step.
4. Optional enrichment inputs (`add_vuln_on_ingest`, `add_license_on_ingest`,
   `add_eol_on_ingest`, `add_depsdev_on_ingest`) can be enabled per dispatch or
   when calling the workflow via `workflow_call`.
5. To run automatically on pushes, PRs, or a schedule, call it from another
   workflow via `uses: ./.github/workflows/guac-analysis.yml`. Repository
   secrets are not forwarded automatically to reusable workflows, so pass
   `GUAC_HEADER_CONTENT` explicitly (or use `secrets: inherit` for a
   same-repository caller):
   ```yaml
   jobs:
     guac:
       uses: ./.github/workflows/guac-analysis.yml
       secrets:
         GUAC_HEADER_CONTENT: ${{ secrets.GUAC_HEADER_CONTENT }}
         # Or for a same-repository caller:
         # secrets: inherit
   ```

## Running GUAC locally

Follow the official [GUAC documentation](https://docs.guac.sh/) and
[`docker-compose.yml`](https://github.com/guacsec/guac/blob/main/docker-compose.yml)
to start a local GUAC server. Once running, ingest the downloaded `guac-sbom`
artifact and query it with `guacone`:

```bash
guacone collect files --gql-addr http://localhost:8080/query ./sbom-input
guacone query vuln --gql-addr http://localhost:8080/query purl "pkg:npm/lodash@4.17.20"
```

## Security & compatibility notes

- All GitHub Actions are pinned to full commit SHAs.
- Workflow permissions are restricted to `contents: read`.
- The `guacone` `v1.1.0` Linux binary is verified against its published SHA-256
  checksum before execution.
- Workflow inputs, variables, and secrets are passed through `env:` blocks, not
  interpolated directly into shell scripts.
- When `GUAC_HEADER_CONTENT` is set, the workflow rejects non-`https://`
  `GUAC_GQL_ADDR` values before creating the header file or invoking `guacone`.
- In `guacone` `v1.1.0`, `cli.HTTPHeaderTransport` attaches `--header-file`
  headers inside `RoundTrip`, so cross-domain HTTP redirects can forward those
  headers to the redirect target. Configure `GUAC_GQL_ADDR` to the final
  non-redirecting HTTPS endpoint, use a narrowly scoped token, and track an
  upstream `guacsec/guac` update that restricts header transmission to the
  configured endpoint origin.
- In `guacone` `v1.1.0`, `collect files` logs `"completed ingestion with error"`
  instead of always exiting non-zero; the workflow checks the output log and
  fails the job if that error appears.

## Updating the pinned version

When upgrading `GUAC_VERSION` in `.github/workflows/guac-analysis.yml`, update
`GUACONE_LINUX_AMD64_SHA256` from the matching release's `guac_checksums.txt`.
