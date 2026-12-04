# Releasing

BrkRaw Viewer follows the unified BrkRaw release standard. Every release goes through the same
steps: prepare, release PR, tag, publish, docs.

## Flow

1. **Prepare.** Run `python scripts/release_prep.py --version X.Y.Z[rcN]` (use the dry-run option
   first). It bumps the version in `pyproject.toml` and the package `__version__` (kept equal),
   updates `CITATION.cff` (version and date), and adds a `RELEASE_NOTES.md` section.
   Refresh the contributor list with `python scripts/update_contributors.py`.
2. **Release PR.** Open the PR (`scripts/release_pr.py` automates it) and merge it to `main` (or to `release/X.Y.Z`, see Release branches) after CI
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

## Release branches

A release can be cut from `main` or from a per-version branch `release/X.Y.Z`. The two flows
coexist: a tag on `main` stays valid.

1. **Create the branch.** Create `release/X.Y.Z` from `main`, or from the `X.Y.(Z-1)` tag for a
   patch line, or from any earlier tag the owner names (for example `release/0.5.0` from the tag
   `0.5.0b9`).
2. **Changes by pull request only.** Everything for that version reaches the branch through a
   pull request, including the version bump from `scripts/release_prep.py`.
3. **Prereleases.** Prereleases `X.Y.Z(a|b|rc)N` are tags on `release/X.Y.Z`. They are published
   as GitHub pre-releases and to TestPyPI.
4. **Final release.** The final `X.Y.Z` tag is made on `release/X.Y.Z` and published to PyPI.
   `release_on_merge.yml` also runs on a push to `release/**` and tags the pushed branch tip.
5. **Merge back.** Afterwards, merge the branch to `main` by pull request and delete it.

`scripts/check_release_ref.py` accepts a tag whose commit is on `origin/release/X.Y.Z` (X.Y.Z is
the tag's base version, so `0.5.0b2` and `0.5.0` both map to `release/0.5.0`) or on the main ref.
Use `--release-ref-prefix` to change the default prefix `origin/release/`. A refusal names both
refs it tried. `release.yml` and `publish.yml` fetch the release branches before this check.
