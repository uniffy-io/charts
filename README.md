# Uniffy Helm charts

Helm charts for [Uniffy](https://github.com/uniffy-io/uniffy).

No chart is released yet.

## Layout

Each chart has its own folder in `charts/` and its own version.

| Chart | What it runs |
|---|---|
| [uniffy](charts/uniffy/) | The app, its workers, Valkey and LiveKit for calls. For small installations also PostgreSQL, object storage and Meilisearch. You bring a Gateway, and your own data stores for everything larger |

## Releases

Charts are published to `oci://ghcr.io/uniffy-io/charts`. Each version has [release notes](https://github.com/uniffy-io/charts/releases) with its changes, its images and the command to check its signature.

Releases are immutable. A published version never changes. A fix is always a new version.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) describes the tests and how a release is made.

## Help

- Installation and configuration: [deployment docs](https://uniffy.io/docs/deployment/)
- Bugs and feature requests: [uniffy-io/uniffy](https://github.com/uniffy-io/uniffy/issues)
- Security: [SECURITY.md](SECURITY.md)

## License

[FSL-1.1-Apache-2.0](LICENSE)
