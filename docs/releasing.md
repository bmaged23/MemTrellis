# Releasing

CI (`.github/workflows/ci.yml`) runs on every push to `main` and every pull request. Delivery
(`.github/workflows/release.yml`) runs only for a version tag.

## What a release publishes
1. The full CI, then a build of the wheel and source archive. **If anything fails, nothing is published.**
2. The container image `ghcr.io/<owner>/<repo>:<version>`, after it has started and answered a health check.
3. A GitHub Release with the package files and their SHA-256 checksums. Versions below 1.0 and dev/alpha/beta/rc
   versions are marked as pre-releases.

Nothing is published to PyPI and nothing is deployed to a server.

## Steps
1. Set the new version in **both** `pyproject.toml` and `src/agent_memory/__init__.py`; update `CHANGELOG.md`.
   Update the image tag in `compose.yaml` if you want local builds to carry it. Merge to `main` and wait for CI.
2. Optional dry run: GitHub, *Actions* -> *release* -> *Run workflow*. Builds and tests everything, publishes nothing.
3. Tag and push (this publishes):
   ```bash
   python scripts/check_release.py                 # shows the version
   git tag -a v0.1.0.dev0 -m "MemTrellis 0.1.0.dev0"
   git push origin v0.1.0.dev0
   ```
   The tag must be exactly `v` followed by the package version, otherwise the release stops.

## After the first release
A new container package may start out **private**. To let others pull it: the package page on GitHub ->
*Package settings* -> *Change visibility*.

## If something goes wrong
Delete the release and its tag on GitHub, and the image version on the package page. Anything others already downloaded
cannot be recalled, so prefer releasing a new fixed version.
