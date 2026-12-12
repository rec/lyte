# Import WLED presets

Use these commands to work with saved presets offline. To play directly
on a WLED string, [configure an installation](guide.md).

## Make a snapshot

Put the controller's `presets.json`, `eff.json`, `fxdata.json`, `pal.json`
and `info.json` in a directory called `snapshot-input`. Keep the originals.

```sh
lyte wled import snapshot-input --output snapshot.json
lyte wled list snapshot.json
```

## Convert to uFor scores

```sh
lyte wled translate snapshot.json --output generated-scores
```

Read the manifest in `generated-scores` to see which presets converted.
Only supported single-segment presets can become scores. The snapshot
retains unsupported presets.

## Recover the native presets

Choose an unused path to export the original WLED presets.

```sh
lyte wled export snapshot.json --output restored.json
```
