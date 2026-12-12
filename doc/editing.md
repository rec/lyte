# Edit a score

Open the local editor from the [checkout root](start.md).

```sh
lyte author --library-config examples/library.toml
```

Select a score. Pause the preview and step through frames to inspect a
change. If a score is blocked, follow the listed dependency or field error.

- **Adjust parameters.** Move the sliders and choose **Download TOML preset**
  to reuse the settings with the original score.
- **Edit a layout.** Select an editable TOML score. Click a light and edit
  its coordinates, or enable dragging. Dragging changes only the visible
  axes. Choose **Apply and download layout**.
- **Change a composition.** Choose **Review composition changes**, check
  the diff, then **Apply and download composition**. If the score changed
  in another tab, review the new diff before applying.

## Keep your work

The editor leaves the original files untouched. Before stopping it, check
**Session edits** and choose **Download all edits (ZIP)**. Keep the relative
paths when copying edited files back into your library.

**Download standalone HTML preview** saves a playable copy. To edit the
score again, keep the TOML files too.
