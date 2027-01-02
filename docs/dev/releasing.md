# Releasing

BrkRaw Viewer follows the unified BrkRaw release standard. Every release goes through the same
steps: prepare, release PR, tag, publish, docs.

## Flow

1. **Prepare.** Run `python scripts/release_prep.py --version X.Y.Z[rcN]` (use the dry-run option
   first). It bumps the version in `pyproject.toml` and the package `__version__` (kept equal),
   writes it into the Rust engine under `src/accel` (see [Rust engine](#rust-engine)), updates `CITATION.cff` (version
   and date), and sets the first heading of `RELEASE_NOTES.md` and its date. So write the notes of the new version first,
   as a new first section `## Unreleased`: the script turns that line into `# Release vX.Y.Z`. Without it, the heading of
   the last release would be overwritten.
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
   **TestPyPI** only. Final versions go to **PyPI**. The seven Python distribution files go up in one upload (see
   [Files of a release](#files-of-a-release)), which is tried up to three times. If all tries fail,
   use **Re-run failed jobs** on the run. In a release run `publish.yml` starts the Windows, macOS and
   [Linux installer](#linux-release-files) workflows after the upload succeeds.
   The Apple Silicon installer is built on the Intel Mac runner and
   attached to the release after its build and the checks of the app inside the dmg; the Intel dmg is attached after
   its install test. The Apple Silicon install test is optional (input `test_arm64` of a manual run).
5. **Docs.** `docs.yml` deploys to `gh-pages` for a final release only, never for a prerelease.
   `docs-check.yml` builds the docs on pull requests.

## Rust engine

The Rust engine of the 3D view is built from `src/accel` into the package itself, as the one compiled file
`brkraw_viewer/_accel`. It carries the version of the viewer; `scripts/verify_release_version.py` checks this and refuses a
`pyproject.toml` that names `brkraw-viewer-accel`, the separate engine package of 0.6.0. The extra `[accel]` is empty and
stays so that `brkraw-viewer[accel]` still installs. For a checkout, see
[Rust engine and numpy](../user/viewer.md#rust-engine-and-numpy).

## Files of a release

The package index receives seven files for `brkraw-viewer`. The installers are separate downloads on GitHub.

| File | Content |
| --- | --- |
| five platform wheels, `cp310-abi3`: Linux x86_64 and aarch64, macOS x86_64 and arm64, Windows 64-bit (`win_amd64`) | the package with the Rust engine |
| one general wheel, `py3-none-any` | the package without the engine; pip takes it where no platform wheel fits, and numpy draws |
| one sdist, `.tar.gz` | the source, with `src/accel` and `scripts/build_accel.py` |

1. **Build.** `accel-wheels.yml` builds each file once. `python -m build` makes the general wheel and the sdist. For each
   platform maturin builds the engine, and `scripts/build_accel.py --into <general wheel> --from <maturin wheel> --out <folder>`
   writes the platform wheel: the general wheel plus the compiled file. The Linux x86_64, macOS x86_64 and Windows wheels are
   then installed in a new environment and draw one picture with the engine (`tools/check_accel_engine.py`). The Linux
   aarch64 and macOS arm64 wheels are cross-built and not run there. The workflow also runs on pull requests, and on pushes
   to `main` and `release/**`, that change the engine or the packaging.
2. **Check.** `publish.yml` runs `scripts/check_release_files.py --tag <tag> --dir dist`: exactly these seven files, with the
   version of the tag and the right contents, and nothing else. `twine check` follows.
3. **Upload.** One job uploads the seven files together. On its first run it stops when one of them is already on the index.

**Trusted publisher.** The upload uses the trusted publisher of `brkraw-viewer`; no second one is needed.

### Linux release files

For a release, `release.yml` starts `publish.yml` with `installers=true`. After the viewer upload succeeds,
`publish.yml` calls **Linux Installer** (`.github/workflows/linux-installer.yml`) directly, as a reusable workflow
(`workflow_call`), with both `viewer_version` and `attach_tag` set to the release tag. It does not dispatch it,
because `gh workflow run` starts a workflow only when its file is on the default branch. The Linux jobs therefore
appear in the **Publish Package** run. The called file and its checkouts are those of the tag, since `release.yml`
runs `publish.yml` at the tag. `publish.yml` passes `prerelease` as an output of its upload job and grants
`contents: write` and `actions: read`. The workflow can still be run by hand (`workflow_dispatch`) with the same
inputs. By default, `brkraw_version` comes from the
lower bound of the `brkraw` requirement in `pyproject.toml`. The `build` job needs the published
`brkraw` wheel and the x86_64 manylinux viewer wheel. It selects PyPI or TestPyPI by each wheel's
version, checks both downloads against the SHA-256 digests from the index and builds the x86_64 installer.
The `packages` job unpacks that installer and builds both system packages from the same files.

| File | Actions artifact |
| --- | --- |
| `BrkRaw-<version>-linux-x86_64.run` | `BrkRaw-Linux` |
| `brkraw-viewer_<package-version>_amd64.deb` | `BrkRaw-Linux-packages` |
| `brkraw-viewer-<package-version>-1.x86_64.rpm` | `BrkRaw-Linux-packages` |

Use the generated names. For example, a release candidate numbered `0.6.1rc3` uses `0.6.1~rc3` in the package names.

The `release` job runs only on `workflow_dispatch` in `BrkRaw/brkraw-viewer` with a nonempty `attach_tag`.
In a called workflow, `github.event_name` is that of the caller, which is `workflow_dispatch` for a release.
It requires `build` and all five jobs below to pass.

1. **`smoke`** runs `tools/linux-installer/test.sh` offline on Ubuntu 22.04 and 24.04. It checks installation,
   startup under Xvfb, fonts, recovery from failed or interrupted installs and removal. The job then installs
   the `.run` again. With network access, `tools/installer-tests/update_from_inside.py` exercises the viewer's
   updater with a higher version of the viewer and a newer `uv`. The job reruns the same installer, checks
   the result and uninstalls BrkRaw.
2. **`smoke-centos7`** installs the `.run` offline in a CentOS 7 container, checks the command, Rust engine
   and Tk import without a display, then uninstalls.
3. **`packages`** runs `tools/linux-installer/packages/test.sh`. It checks metadata, dependencies, ownership
   and permissions, compares the unpacked files and exercises the launcher offline under Xvfb. Tests cover
   refusal to run as root, first start, `--check`, package upgrades, keeping a newer viewer and `--uninstall`.
4. **`packages-deb`** installs and removes the `.deb` with APT on Ubuntu.
5. **`packages-rpm`** installs and removes the `.rpm` with DNF in Rocky Linux and Fedora containers.

Both package manager jobs run `brkraw-viewer --check` as an ordinary user under Xvfb, remove the system
package, run the user's own launcher with `--check` and remove the user's copy.

The `release` job downloads both Actions artifacts and checks `dist/BrkRaw-*-linux-x86_64.run`,
`packages/*.deb` and `packages/*.rpm`. If any pattern has zero or multiple matches, or the single match
is not a regular file, the job stops before uploading anything.
With `contents: write` permission, the job automatically attaches the `.run`, `.deb` and `.rpm` to the
GitHub Release for `attach_tag`, replacing any assets with the same names (`--clobber`).
Check that all three files appear under **Assets**.
See [Install on Linux](../install-linux.md) for the user commands.

Before announcing the downloads, check the Linux results from `tests/test_updater.py`. These tests use
a stand-in viewer to check restarts from the menu and terminal, including a terminal closed during an update.

Also run the following test from the repository root with the path to the built installer.
Replace the example filename with the one you built. The test needs network access to PyPI,
`xvfb-run`, `setsid` and `flock`. It fails if the index has no newer `uv` for Linux.

```bash
bash tools/linux-installer/test-updates.sh dist/BrkRaw-0.6.1-linux-x86_64.run
```

The test installs BrkRaw, updates to a higher viewer version and a newer `uv` from inside the viewer,
then runs the same installer again. It simulates interrupted updates, checks recovery and verifies that
removal fails while the update lock is held. It opens a study with both the launcher and the command from
the desktop entry, checks that removal fails while the viewer is open, then closes it and removes the test installation.

Both this test and the Ubuntu `smoke` job use `tools/installer-tests/update_from_inside.py`. It gives the
bundled viewer wheel a higher version number for the test. It pins the two local wheels it passes to the
updater (`brkraw` and `brkraw-viewer`) with SHA-256. The updater fetches dependencies and `uv` from PyPI
without SHA-256 pins from the test.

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
