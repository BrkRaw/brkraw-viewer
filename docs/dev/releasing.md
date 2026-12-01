# Releasing

BrkRaw Viewer follows the unified BrkRaw release standard. Every release goes through the same
steps: prepare, release PR, tag, publish, docs.

## Flow

1. **Prepare.** Run `python scripts/release_prep.py --version X.Y.Z[rcN]` (use the dry-run option
   first). It bumps the version in `pyproject.toml` and the package `__version__` (kept equal),
   updates `CITATION.cff` (version and date), and adds a `RELEASE_NOTES.md` section.
   Refresh the contributor list with `python scripts/update_contributors.py`.
2. **Release PR.** Open the PR (`scripts/release_pr.py` automates it) and merge it to `main` after CI
   passes. The release workflow detects the version change on merge.
3. **Tag and GitHub Release.** `release.yml` runs only on `workflow_dispatch` or on the merge
   trigger, never on a plain push or tag push. It creates a bare tag (`X.Y.Z` or `X.Y.ZrcN`, no
   `v`) and a GitHub Release, marked prerelease for `a`, `b` and `rc` versions.
4. **Publish.** `publish.yml` uses trusted publishing. Pre-release versions (`a`/`b`/`rc`) go to
   **TestPyPI** only. Final versions go to **PyPI**.
5. **Docs.** `docs.yml` deploys to `gh-pages` for a final release only, never for a prerelease.
   `docs-check.yml` builds the docs on pull requests.

## Version, contributors and citation

- The version in `pyproject.toml`, `__version__` and `CITATION.cff` must be equal; the tag must
  match it (`scripts/verify_release_version.py` checks this).
- Contributors are regenerated from the GitHub history by `scripts/update_contributors.py` and
  published on the [Contributors](contributors.md) page.
- `CITATION.cff` at the repository root is the source for citation metadata (authors, version,
  date). Keep the README citation block in line with it.

## Rules

- No secrets in files; publishing uses trusted publishing, not tokens.
- Jobs that publish or deploy are guarded with `if: github.repository == 'BrkRaw/brkraw-viewer'`.
- A release changes version and metadata files only; do not edit code under `src/` as part of it.
