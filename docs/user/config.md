# Config

The Config tab is a settings form for the BrkRaw `config.yaml`. A list of sections (General, Output, Viewer > Display, Viewer > Scan list, Viewer > Cache, Viewer > Work, Registry, Packages, and one section for each extension that declares settings) sits on the left; the
typed fields of the chosen section are on the right (check boxes, number entries with their range, drop-downs and tables).
A modified field is marked, and **Search** filters the fields by name or description. **Save** writes the modified values
(comments and unknown keys are kept), **Backup** writes a time-stamped `.bak` copy next to the file, **Reset** (**All** or **This section**) returns fields to the BrkRaw defaults,
and the **...** menu has **Edit as YAML...** for the raw text. Keys that have no definition are listed under "Not documented". **Manage packages...**
(Packages section) opens the [Plugin manager](plugins.md) for CLI plugins. Extensions and hooks add their own fields through
`settings_schema` ([Viewer API](../dev/viewer-api.md#settings-schema-config-tab)). The viewer keeps its own settings under the `viewer:` key of
that file, so teams can share one configuration.

## Viewer settings

```yaml
viewer:
  cache:
    memory_limit_mb: auto   # auto = 16 % of the installed memory (at least 512 MB); a number = MB; 0 = never ask
    max_gb: 20              # size bound of the scan cache folder used by Full load; 0 = no bound
    hook_memory_percent: 25 # with a converter hook on: ask when its peak passes this % of the installed memory; 0 = off
    # path: cache           # optional, see "Disk cache" below
  work:
    keep: true              # keep ROIs, labels and layers of each study; false = off
  hook:
    auto_apply: false       # true = turn the Hook Apply button on when a scan with a usable hook is opened
  plugins:
    installer: auto         # auto, pip or uv; used by the Plugin manager
  registry:
    path: viewer/registry.jsonl
    # columns:              # Datasets window columns; each has key, title, width, hidden
    #   - {key: basename, title: Name, width: 180}
  worker:
    popup: true             # read at start-up and on Refresh; has no effect in this version
```

- `viewer.cache.memory_limit_mb`: the memory notice below. Missing or `auto`: 16 % of
  the installed memory, at least 512 MB. A number is used as written (an older config
  that still holds `1536` keeps that number); `0` never asks.
- `viewer.cache.max_gb`: the size bound, in GB, of the scan cache folder
  `<cache>/viewer/scans` that Full load uses. It holds copies of archived or network
  `2dseq` data and converter hook results; scans in a plain folder are memory-mapped in
  place and use no space there. Default `20`; `0` means no bound. When a new entry would
  pass the bound, the least recently used entries are removed first. `brkraw cache info`
  shows the folder and `brkraw cache clear` removes it.
- `viewer.cache.hook_memory_percent`: the hook notice ("Converter hook peak" below).
- `viewer.work.keep`: default `true` (on). The viewer keeps the ROIs, labels and layers of each study and puts them back
  when it is opened again, see [Your work comes back](viewer.md#your-work-comes-back). A change applies from the next
  opening of a study; `false` reads and writes nothing from then on and deletes nothing. It is in the Config tab under
  **Viewer > Work**.
- `viewer.hook.auto_apply`: default `false`: the **Apply** button of the converter hook starts off for every scan you
  open. `true` restores the earlier behavior (on when the scan has a usable hook). It is in the Config tab under
  **Viewer > Display**. See [Controls](viewer.md#controls).
- `viewer.plugins.installer`: default `auto`; `pip` or `uv` forces that installer. It is also the **Installer** choice of
  the [Plugin manager](plugins.md#install-and-remove), which writes it.
- `viewer.registry.path` names the first registry, initially **My datasets**. The
  default is `viewer/registry.jsonl`. Relative paths start in the BrkRaw config
  folder. See [Registry files](#registry-files) to choose another list.
- `viewer.registry.columns` lets you choose columns for the [Datasets window](viewer.md#datasets-window)
  and `brkraw viewer-registry list`. The window always adds **State** and shows
  **Registry** in **All registries**. The command omits `path` and adds **Missing**
  unless you define a `missing` column yourself.
- `viewer.worker.popup`: the viewer reads this value, but nothing in this version uses
  it; the worker log is available from the status bar.

The Convert tab also reads the BrkRaw layout settings (template, entries and slicepack
suffix) from the same file through `brkraw`.

Save writes `config.yaml` with your changes. The memory limit and the worker setting are read
again when you press **Refresh** and when the viewer starts.

## Registry files

The viewer keeps the list of known registries and the last choice in
`viewer/datasets.json` under the BrkRaw config folder. If that name is taken by
another file, it tries `viewer/datasets-2.json`, and so on. The window stores
lists it creates with **New...**, **Save as...**, **Import...** or
**Copy to > New registry...** in `viewer/registries/` under the same folder.
**Open a registry file...** uses the file where it is. Never set a registry
path to the viewer's lock file (for example, `.lab.jsonl.lock`).

The **Datasets** window starts with the registry you last chose, or the first
registry if you have never chosen one. To start with a different file, use
`brkraw viewer --registry lab.jsonl`. The `--registry` option takes precedence
over `BRKRAW_VIEWER_REGISTRY_PATH`. Without `--registry`, the viewer starts
with the file named by that environment variable whenever it is set.
Neither option changes `viewer.registry.path` or the saved choice at startup.

If the file is new to the viewer, its path appears next to **Registry** for
that run. To keep it in the menu, select that path in **Registry** or use
**Registry actions > Open a registry file...**. If you select a path before the
file exists, the viewer records it once the file is created.

At the command line, `brkraw viewer-registry` ignores the last choice in the
window. It uses `BRKRAW_VIEWER_REGISTRY_PATH` if set, otherwise the first
registry at `viewer.registry.path`. To override both for one command, use
`viewer-registry -t` (`--target`), as in `brkraw viewer-registry list -t lab`.
This lists `lab.jsonl` because `-t` adds `.jsonl` to a name with no extension.
`--registry` and `BRKRAW_VIEWER_REGISTRY_PATH` use the name as given. All
three resolve relative paths from the working directory.

## Memory notice

The viewer's worker process reads the data; the window shows one frame at a time. When
a whole scan is read (a single-frame scan, the Timecourse window, or a converter hook
that returns every frame), the worker keeps that one copy so later frames and
timecourses take milliseconds. When you select another scan, the worker frees what it
held for the previous one.

Before it reads a scan, the viewer computes the size of that data from the scan
parameters (`VisuCoreSize` x `VisuCoreFrameCount` x word size in `visu_pars`; nothing is
read yet). When a converter hook is on and the hook can report the size of what it
returns (brkraw-sordino does), that size is used instead. If this size plus what the
worker still holds for other shown data is over `viewer.cache.memory_limit_mb`, it asks
whether to load it. If the size cannot be computed, it does not ask. The notice applies
to the Viewer tab only; Convert does not ask.

- **Yes** is remembered for that scan and reconstruction, with the converter hook and
  hook options that were on, until you open another dataset, so the viewer does not ask
  again for it. Turning a hook on, or changing its options, is a different load and asks
  by itself.
- **No** cancels that load only. Turning the hook off and on again, pressing **Apply** in
  Hook Options, selecting the scan or reconstruction again, or pressing Refresh asks
  again; a plain load, or a load with other hook options, is not blocked by an earlier No.

Measured on one 298.6 MB scan (72 x 72 x 32 x 900, int16) with brkraw 0.6.1rc1: showing
one frame keeps the worker near 80 MB; reading the whole scan for the Timecourse
window holds one copy, about 1.1 times the data (worker about 370 MB, folder and zip);
the main window process does not copy the frames it receives. Reading every frame at
once (a converter hook) briefly needs about twice the data while the frames are handed
to the window.

The limit is `auto` unless you set a number: 16 % of the memory installed in the computer
(8 GB gives 1,310 MB, 16 GB gives 2,621 MB), but never less than 512 MB. The viewer reads
the installed memory when it starts and on Refresh (Windows: `GlobalMemoryStatusEx`; if the
memory cannot be read, 4 GB is assumed and the notice says so). A number in
`viewer.cache.memory_limit_mb` always wins over the automatic value, including the `1536`
that earlier versions wrote as the default; `0` turns the question off. Earlier viewer
versions used 600 MB per scan, because with brkraw before 0.6.1 reading needed 3 to 5 times
the data size.

Going over the limit is a warning, not a stop: the notice says how much would be held, the
limit and where the limit comes from (the percentage and the installed memory, or your
setting, and the 512 MB minimum when it applies). **Yes** continues, **No** cancels that load.
`cache.enabled` and `cache.max_items` were never read by the viewer; they are removed from
the defaults and ignored if they are still in an existing `config.yaml`.

### Converter hook peak

A converter hook such as brkraw-sordino reconstructs one volume at a time, so what matters
is not only the size of the result. When the hook can report its peak memory use
(`peak_nbytes`; brkraw-sordino does), the viewer compares **that peak plus what it already
holds for other data** with `viewer.cache.hook_memory_percent` of the installed memory
(default 25 %, so 4 GB on a 16 GB computer). The peak the hook reports already contains one
volume's reconstruction, the result image (every frame it returns) and three cached frames,
so the viewer does not add the image again. If it is over, or the data held is over the
memory limit above, the viewer asks **once**: the notice shows the peak, its percentage of
the installed memory and the share it asks above. Yes and No work as for the memory limit.

- `0` turns this question off; `memory_limit_mb: 0` (never ask) turns it off as well.
  A value of 100 or more means "only ask above the installed memory"; a value that is not a
  number uses 25.
- The share should be larger than the 16 % automatic limit, otherwise the memory limit
  question already covers it.
- When the peak is over the hook's own limit (brkraw-sordino: half of the installed memory
  unless you set another), the hook will refuse the load by itself and tell you what to
  change, so the viewer does not ask first; you see the hook's message.
- A hook that does not report a peak and a plain load without a hook are not affected.
  A load whose reconstruction cache already exists is judged by the same rule: its peak is
  only the result image and three cached frames, so it is small unless the image itself is
  large.
- The 25 % is a proposal, not a measured value. The hook's estimate is at most twice the
  measured use, so the notice can come before the memory is really short.

## Disk cache

`viewer.cache.path` names a folder for cache files (relative paths are taken from the
BrkRaw config folder; `cache` there when the setting is empty). When you close the
viewer, it checks this folder and, if it holds files, asks whether to clear it. The
Timecourse window no longer writes files: the worker answers each voxel's series from
the data it holds (earlier versions wrote a temporary `.npy` file of the whole series
here).
