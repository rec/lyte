# Testing lyte

Use the locked environment from the [setup instructions](../README.md#setup).
Run `python -m pytest -q` for the parallel suite. To reproduce a failure
serially, add `-n 0`.

Regenerate CLI help only after an intentional interface change. Run
`python -m pytest tests/test_cli_help.py -q -n 0 --force-regen` and review
the fixture diff before committing it. Ordinary tests read the fixture.

Unit tests cannot confirm the physical layout, MIDI routing, network
recovery or fixture blackout. See the [user guide](guide.md) for those checks.

## Resource measurements

Run `python -m tests.resource_usage` from the checkout root. To measure
the installed package with the same workloads, run
`python -I tests/resource_usage.py`. Compare median CPU time across five
runs on the same machine and check that frame hashes agree. Preview peaks
cover allocations traced during export, excluding score preparation. The
recording sample counts delivery lines and the end marker without a header.

For an optional JavaScript check, run `python -m pytest -n 0 tests/test_preview.py`.
Locate the generated `rings.html` in pytest's temporary output and run
`node tests/preview.mjs PATH_TO_RINGS_HTML` with Node 23. This checks
decompression, frame timing and resize handling with a simulated canvas.
