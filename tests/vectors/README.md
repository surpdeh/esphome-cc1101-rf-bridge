# Golden vectors

Frames and pulse trains for the three protocols, plus requests the firmware must reject.
Format: [SCHEMA.md](SCHEMA.md).

These files are shared by the firmware host tests (`tests/firmware/`) and the Home Assistant
integration tests (`tests/integration/`). Do not edit them by hand.

Regenerate and verify:

```sh
python3 tools/gen_vectors.py
RF_POC_HOST=user@host RF_POC_DIR=/path/to/poc python3 tools/check_vectors.py   # or: --poc-dir DIR
```

`gen_vectors.py` is a stand-alone encoder (stdlib only) and the reference request validator.
`check_vectors.py` re-checks every vector against the maintainer's separate proof-of-concept
implementation (not in this repo; fetched by scp, or given with `--poc-dir`), and fails if the
committed files are not what `gen_vectors.py` produces. All vectors use synthetic DIP settings,
remote ids and blind addresses.
