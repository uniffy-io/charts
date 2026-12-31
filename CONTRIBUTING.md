# Contributing

You need Helm, Docker and [uv](https://docs.astral.sh/uv/).

## Tests

```bash
uv run --no-project --with-requirements tests/requirements.txt python -m unittest discover -s tests
```

| Test | What it checks |
|---|---|
| `test_chart.py` | The rendered chart, without a cluster |
| `test_postgres.py`, `test_search.py`, `test_storage.py`, `test_valkey.py` | Each server of the chart in Docker, with the rights of its users |
| `test_cluster.py` | An installation in a throwaway k3s in Docker |
| `test_release.py` | The release script |

Add `-p test_chart.py` to run one of them.

`tests/expected` holds the rendered output for each file in `tests/values`. After a change you want, set `UPDATE_EXPECTED=1` and review the difference.

## Pull requests

If a pull request changes a chart, its description needs a `## Release notes` part. The template shows the format. Write for people who run the chart, or write `None`. The description becomes the commit message, and the release takes the entries from there.

The summary of the test run shows the notes of the next release.

If the version in `Chart.yaml` is already published, raise it in the same pull request:

- **Patch** for fixes.
- **Minor** for new features. Before 1.0.0 also for breaking changes.
- **Major** for breaking changes from 1.0.0 on.

The tests refuse a published version, and a step that is too small for a breaking change.

## New Uniffy version

This command sets `appVersion` and the image digests. It takes the digests from the signed list of the Uniffy release and needs [cosign](https://github.com/sigstore/cosign) 3:

```bash
uv run scripts/release.py app uniffy 0.0.10
UPDATE_EXPECTED=1 uv run --no-project --with-requirements tests/requirements.txt \
  python -m unittest discover -s tests -p test_chart.py
```

## Release

1. Check that `main` is green. Its test summary shows the release notes.

2. Create and push the tag. It consists of the chart and the version in `Chart.yaml`:

   ```bash
   git switch main && git pull
   git tag uniffy-0.1.0
   git push origin uniffy-0.1.0
   ```

The workflow then does the rest:

1. It checks that the tag is on `main`, fits `Chart.yaml`, and that the image digests are those of the signed Uniffy release.
2. It runs all tests.
3. It publishes the chart, signs it and records its build provenance.
4. It downloads the chart without a login and verifies the signature.
5. It creates the GitHub release with the notes, the chart, the list of images and their signatures.

If a step fails, run the failed jobs again. The same commit always gives the same package. A published version is never replaced. If the chart itself needs a fix, release a new version.

To try a release first, use a version such as `0.1.0-rc.1`. Helm installs it only if people ask for this version.

The first release of a new chart stops at step 4, because GitHub creates packages as private. Make the package public in its settings, then run the failed jobs again.
