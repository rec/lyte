# Your first preview

Install Git and uv. Set up GitHub SSH access so uv can fetch tinkly.
From the lyte checkout, create the Python environment.

```sh
uv sync --frozen --no-editable
```

Activate it with `source .venv/bin/activate` on macOS or Linux, or
`.\.venv\Scripts\Activate.ps1` in Windows PowerShell. Run the examples
from the checkout root.

## Try Aurora

```sh
lyte preview aurora --library-config examples/library.toml --output aurora.html
```

Open `aurora.html` in a browser that supports `DecompressionStream`.
The preview works offline. Choose a new filename each time.

## Find another score

```sh
lyte preview --library-config examples/library.toml
```

Replace `aurora` with a name from the list. If names repeat, use the
full selector, such as `examples:/aurora.toml`.

For your own scores, register their directory in
`~/.config/ufor/library.toml`. Then omit `--library-config`.

```toml
[[libraries]]
name = "home"
root = "scores"
```

Put the `scores` directory beside `library.toml`.
