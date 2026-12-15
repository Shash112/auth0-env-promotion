# dev: source tenant (export only)

Developers change configuration in the Dev Auth0 tenant. The `export-from-source` workflow exports it
to code. The pipeline never applies to Dev, so it has no state, backend or per-env value files.
Its Auth0 credentials and domain live in AWS: `auth0/dev/m2m` and `/auth0/dev/domain`.
