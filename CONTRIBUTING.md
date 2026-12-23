# Contributing

Bug reports and small, focused pull requests are welcome. For a larger change, open an issue first.

1. Set the project up as described in the [README](README.md#installation).
2. Make the change, and add or update a test if behaviour changes.
3. Run `python -m pytest`. The tests need no API key.
4. Open a pull request that says what changed and why.

If you change a threshold in `src/metrics.py`, change the matching section of `sop/cold_chain_incident_sop.md` too. The two must agree.

Never commit `.env`, API keys or real shipment data.
