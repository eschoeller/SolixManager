# Releasing

1. Set the version in `pyproject.toml` and move the "Unreleased" entries in
   `CHANGELOG.md` under that version with today's date.
2. Merge that to `main` and wait for CI.
3. Tag and push: `git tag v0.1.0 && git push origin v0.1.0`.

The `Release` workflow builds the package and publishes it to PyPI.

## One-time setup

The workflow uses PyPI trusted publishing, so no token is stored in the
repository. Before the first release, on pypi.org add a pending publisher for
the project `solixmanager` with owner `eschoeller`, repository
`SolixManager`, workflow `release.yml` and environment `pypi`.
