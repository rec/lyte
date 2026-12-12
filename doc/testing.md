# Testing lyte

Use the locked environment from the [setup instructions](../README.md#setup).
Run `python -m pytest -q` for the parallel suite. To reproduce a failure
serially, add `-n 0`.

Regenerate CLI help only after an intentional interface change. Run
`python -m pytest tests/test_cli_help.py -q -n 0 --force-regen` and review
the fixture diff before committing it. Ordinary tests read the fixture.

Unit tests cannot confirm the physical layout, MIDI routing, network
recovery or fixture blackout. See the [user guide](guide.md) for those checks.
