# CI/CD and releasing

<img src="../assets/ci-cd-pipeline.svg" alt="Push, test, check, build, and publish only on version tags." width="100%">

CI (`.github/workflows/ci.yml`) runs on every push to `main` and every pull request. Delivery
(`.github/workflows/release.yml`) runs only for a version tag.

## What a release publishes
1. The full CI, then a build of the wheel and source archive. **If anything fails, nothing is published.**
2. The container image `ghcr.io/<owner>/<repo>:<version>`, after it has started and answered a health check.
3. The same image on Docker Hub, `<user>/<repo>:<version>`, and as `latest` when it is the highest plain `X.Y.Z`
   version (dev and release-candidate versions never move `latest`). This is a separate job: if it fails, the other
   outputs are still published, and you can *Re-run failed jobs*.
4. A GitHub Release with the package files and their SHA-256 checksums. Versions below 1.0 and dev/alpha/beta/rc
   versions are marked as pre-releases.

Nothing is published to PyPI and nothing is deployed to a server.

## One-time setup: Docker Hub
1. Docker Hub -> *Account settings* -> *Personal access tokens* -> generate one with **Read & Write** access.
2. GitHub repository -> *Settings* -> *Secrets and variables* -> *Actions* -> *New repository secret*, named
   `DOCKERHUB_TOKEN`. Never put the token in a file in the repository.
3. Only if your Docker Hub user differs from the GitHub owner: add a repository *variable* `DOCKERHUB_USERNAME`.

The Docker Hub overview is not updated automatically; its text is in [dockerhub-overview.md](../../docker/dockerhub-overview.md)
(update the version tags there when releasing).

## Steps
1. Set the new version in **both** `pyproject.toml` and `src/agent_memory/__init__.py`; update `CHANGELOG.md`.
   Update the image tag in `compose.yaml` if you want local builds to carry it. Merge to `main` and wait for CI.
2. Optional dry run: GitHub, *Actions* -> *release* -> *Run workflow*. Builds and tests everything, publishes nothing.
3. Tag and push (this publishes):
   ```bash
   python tools/check_release.py                 # shows the version
   git tag -a v0.2.0 -m "MemTrellis 0.2.0"
   git push origin v0.2.0
   ```
   The tag must be exactly `v` followed by the package version, otherwise the release stops.

## After the first release
A new container package may start out **private**. To let others pull it: the package page on GitHub ->
*Package settings* -> *Change visibility*.

## If something goes wrong
Delete the release and its tag on GitHub, and the image version on the package page. Anything others already downloaded
cannot be recalled, so prefer releasing a new fixed version.
