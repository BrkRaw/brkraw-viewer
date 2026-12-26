# Extensions

Extensions exist so the default viewer can stay lightweight while specialized
workflows (MRS, BIDS, etc.) live in their own packages. This keeps the GUI
small for scanner environments but still lets teams build richer interfaces.

BrkRaw Viewer supports optional extensions via the `brkraw.viewer.hook` entry
point. An extension opens from the **Extensions** menu in its own window, and it
can work alongside converter hooks or CLI hooks because they share the same rule/spec
system.

## Installing extensions

Install the extension package in the same environment as `brkraw-viewer`:

```bash
pip install <extension-package>
```

In the BrkRaw family, `brkraw-mrs`, `brkraw-dti` and `brkraw-bids` declare a
`brkraw.viewer.hook` entry point in their `pyproject.toml`.

## Selecting an extension

Extensions are opened manually from the **Extensions** menu, right of the Hook
controls; none is opened at start. Each one opens in its own window, and picking
an extension that is already open (marked "(open)") raises its window. The menu
shows "No extensions installed" when no hook is installed, and also has
**Install extensions...** and **Reload**. An extension that needs a dataset is
disabled while none is open, and its window is closed with the dataset.

An extension window has its own widgets. To work with the Viewer tab it uses
what the host provides; see [Viewer Hooks](../dev/hooks.md) and the
[Viewer API](../dev/viewer-api.md).
