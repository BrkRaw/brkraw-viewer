# Releasing

BrkRaw Viewer follows the unified BrkRaw release standard. Every release goes through the same
steps: prepare, release PR, tag, publish, docs.

## Flow

1. **Prepare.** Run `python scripts/release_prep.py --version X.Y.Z[rcN]` (use the dry-run option
   first). It bumps the version in `pyproject.toml` and the package `__version__` (kept equal),
   writes it into the Rust engine under `src/accel` and both engine pins (see [Rust engine](#rust-engine)),
   updates `CITATION.cff` (version and date), and adds a `RELEASE_NOTES.md` section.
   Refresh the contributor list with `python scripts/update_contributors.py`.
2. **Release PR.** Open the PR (`scripts/release_pr.py` automates it) and merge it to `main` (or to `release/X.Y.Z`, see Release branches) after CI
   passes. The release workflow detects the version change on merge.
3. **Tag and GitHub Release.** `release.yml` runs only on `workflow_dispatch` or on the merge
   trigger, never on a plain push or tag push. It creates a bare tag (`X.Y.Z` or `X.Y.ZrcN`, no
   `v`) and a GitHub Release, marked prerelease for `a`, `b` and `rc` versions.
   The text of the release page and of the announcement is the section `# Release vX.Y.Z` of that version from
   `RELEASE_NOTES.md` (written by `scripts/release_notes_section.py`), followed by a link to the full file. If
   `RELEASE_NOTES.md` has no section for the version, `release.yml` stops before the release is made.
   Then add the section on the release branch by pull request. `release_on_merge.yml` does not move a tag that
   already exists: it skips the tagging and starts `release.yml` from the old tag, which still lacks the section and
   stops again. So delete that tag first (`git push origin :refs/tags/X.Y.Z`), then merge the pull request with the
   `release` label to release again.
4. **Publish.** `publish.yml` uses trusted publishing. Pre-release versions (`a`/`b`/`rc`) go to
   **TestPyPI** only. Final versions go to **PyPI**. Each upload is tried up to three times. If all tries fail,
   use **Re-run failed jobs** on the run. The engine is uploaded before the viewer (see
   [Rust engine](#rust-engine)). In a release run `publish.yml` starts the Windows and macOS installer
   workflows after the viewer upload has succeeded. The Apple Silicon installer is built on the Intel Mac runner and
   attached to the release after its build and the checks of the app inside the dmg; the Intel dmg is attached after
   its install test. The Apple Silicon install test is optional (input `test_arm64` of a manual run).
5. **Docs.** `docs.yml` deploys to `gh-pages` for a final release only, never for a prerelease.
   `docs-check.yml` builds the docs on pull requests.

## Rust engine

The Rust engine of the 3D view (`brkraw-viewer-accel`, in `src/accel`) is released with the viewer and carries the
same version. `pyproject.toml` pins it twice:

- in `dependencies`, with an environment marker, so that `pip install brkraw-viewer` brings the engine on CPython
  3.10 or newer on Windows (64-bit Intel/AMD), macOS and Linux (x86_64, aarch64). Elsewhere, and with
  `BRKRAW_VIEWER_3D=numpy`, the 3D view is drawn with numpy: the same picture, but slower;
- in the extra `[accel]`, which is no longer needed and still accepted.

The marker lists the platforms for which `publish.yml` builds a wheel; change the two together.

**Order of the uploads: engine first.** `publish-accel` needs the engine build (`accel`), and `publish` (the viewer)
needs `build` and `publish-accel`. A failed engine build or upload therefore stops the viewer upload, because the
viewer cannot be installed without the engine.

**Trusted publisher.** The engine is its own project on PyPI. `brkraw-viewer-accel` needs its own trusted publisher
there before the first final release; the publisher of `brkraw-viewer` does not cover it.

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

**Rule: `main` keeps only final releases.** `main` holds the last final release. New work goes to
`release/X.Y.Z`. Prereleases (`aN`, `bN`, `rcN`) are tags on `release/X.Y.Z` and never reach
`main`. Existing tags on `main` stay valid.

- **CI job `main-final-only`.** It runs on pull requests with base `main` and runs
  `python3 scripts/check_main_version.py`, which fails when the package version is a prerelease.
  A release PR to `main` therefore carries the final version only.
- **Squash merge tags too.** `release_on_merge.yml` runs on a push to `main` or `release/**` and
  looks up the pull request of the pushed commit through the API, so a squash merge (whose message
  does not start with "Merge pull request") tags as well. The `release` label rule still applies.
  On `main` a prerelease version is never tagged (logged and skipped).

1. **Create the branch.** Create `release/X.Y.Z` from `main`, or from the `X.Y.(Z-1)` tag for a
   patch line, or from any earlier tag the owner names (for example `release/0.5.0` from the tag
   `0.5.0b9`).
2. **Changes by pull request only.** Everything for that version reaches the branch through a
   pull request, including the version bump from `scripts/release_prep.py`.
3. **Prereleases.** Prereleases `X.Y.Z(a|b|rc)N` are tags on `release/X.Y.Z`. They are published
   as GitHub pre-releases and to TestPyPI.
4. **Final release.** The final `X.Y.Z` tag is made on `release/X.Y.Z` and published to PyPI.
   `release_on_merge.yml` also runs on a push to `release/**` and tags the pushed branch tip.
5. **Merge back.** Afterward, merge the branch to `main` by pull request and delete it.

`scripts/check_release_ref.py` accepts a prerelease tag only when its commit is on
`origin/release/X.Y.Z` (X.Y.Z is the tag's base version, so `0.5.0b2` maps to `release/0.5.0`); on
`main` it is refused. A final tag is accepted on `origin/release/X.Y.Z` or on the main ref.
Use `--release-ref-prefix` to change the default prefix `origin/release/`. A refusal names both
refs it tried. `release.yml` and `publish.yml` fetch the release branches before this check.
