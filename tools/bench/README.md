# tools/bench: automated bench tests and soak monitor

Scripts that exercise a **real board** (D1 mini + CC1101) running the self-test firmware
[`examples/bench-selftest.yaml`](../../examples/bench-selftest.yaml), watch it over the serial port and with an RTL-SDR, and check the
result. Results and the manual checklist for the rest: [`docs/BENCH-TESTS.md`](../../docs/BENCH-TESTS.md).

Python 3 stdlib plus `numpy` (decoder) and `pyserial` (serial logger); both are in an ESPHome virtualenv. The SDR needs the `rtl_sdr`
command. Nothing here contains host names or credentials: the serial port and directories are arguments or environment variables.
Use the commands below on the machine that has the board and the dongle (the **bench host**); copy the repository there.

## Safety

The self-test firmware **transmits by itself**, at -20 dBm, with synthetic codes only: Lucci DIP `1-1-1-1` / `1-0-1-0`, `213280` remote
ids `0xFFFF` / `0xF00D`, RTS addresses `0xABCDEF` / `0xA1B2C3`. A neighbour's fan that happens to use one of those DIP settings
would react, so keep the bursts short and do not leave it running where that matters. Never use the address of a real blind.

## Files

| File | Purpose |
|---|---|
| `selftest_cases.py`, `gen_selftest_data.py` | the hostile / invalid request table (all of `tests/vectors/invalid.json` plus about 90 more) and the generator of `examples/packages/selftest_data.h` (`--check` verifies it is up to date) |
| `serial_log.py` | timestamped, size-limited, rotating serial logger that survives unplugging and never resets the board (DTR/RTS stay low); optional `--events` file keeps boot, status and warning lines much longer |
| `rfdecode.py` | numpy streaming decoder: IQ in, Lucci (12 / 24 bit) and RTS frames out (bits, bytes, counter, checksum, preamble, run lengths, carrier offset) |
| `sdr_capture.py` | runs `rtl_sdr` for N seconds tuned **between** the two carriers (433.70 MHz, 1.024 MS/s: Lucci 433.98 = +280 kHz, RTS 433.42 = -280 kHz), decodes on the fly, writes decoded frames only (no IQ files) |
| `analyze_log.py` | parses the serial log: boots and reset reasons, heap trend, result counts, every hostile case against its expected code, floods, valid requests against the encoder's frame count |
| `txcheck.py` | matches an SDR capture with the log: content, frame counts, RTS preamble, timing against the golden-vector nominal values, carrier frequencies |
| `soak.sh`, `soak_verify.py`, `soak_report.py` | unattended soak: detached logger + periodic SDR check, report, stop |
| `bench_session.sh` | N consecutive SDR captures, each checked with `txcheck.py` against the running serial log |

## Run the tests

```bash
# 1. firmware (bench profile: valid request every 12 s, hostile case every 2 s); needs examples/secrets.yaml (placeholders are fine)
cd examples && esphome run bench-selftest.yaml --device /dev/ttyUSB0          # first flash over USB
# 2. serial log, in the background
python3 tools/bench/serial_log.py --port /dev/ttyUSB0 --out work/bench.log &
# 3. five minutes of air, decoded on the fly, then compared with the log
python3 tools/bench/sdr_capture.py --seconds 300 --out work/air.jsonl         # stop other users of the dongle first
python3 tools/bench/txcheck.py work/air.jsonl work/bench.log --json work/tx.json
# 4. serial-only analysis: hostile cases, floods, heap, reboots
python3 tools/bench/analyze_log.py work/bench.log --details
```

`txcheck.py` exits 0 only if every request the board reported as sent was found on air with the right content and frame count, and
no unexpected burst appeared. Its timing table lists, per protocol, mean / std / min / max against the nominal value of the golden
vectors (`--tol`, default 5 %).

Profiles of the firmware (substitutions, `esphome -s name value ...`): `valid_period`, `hostile_period` (seconds; the soak uses 45 and 30),
`tx_power` (default -20 dBm), `freq_test_at` (uptime in s of a one-shot `config/set freq_mhz` test, followed by a planned reboot;
needed because that setting applies to every protocol until reboot).

Serial log lines of the self-test (tag `st`): `BOOT`, `INJ <seq> V <payload>` (valid request), `INJ <seq> H <case> exp=<code> <note>`
(hostile case, see `selftest_cases.py`), `INJ <seq> F ...` (flood), and once a minute
`ST up= boot= heap= min= blk= frag= sta= stall= ok= bp= uproto= ubtn= oor= busy= big= uns= cfg_ok= cfg_err= inj=v/h/f mism= ctr=`
(results counted by code from the component's own log lines, `mism` = hostile cases whose immediate result differed from the expected code).

## Soak

```bash
export SOAK_DIR=$HOME/soak PORT=/dev/ttyUSB0 PYTHON=$HOME/esphome-venv/bin/python
tools/bench/soak.sh start      # detached logger (5 x 5 MB raw + 3 x 2 MB events) and verifier (60 s of air every 15 min -> decode_checks.csv)
tools/bench/soak.sh report     # summary
tools/bench/soak.sh stop
```

Disk use is bounded: about 40 MB of logs at most plus the CSV; the verifier stores no IQ.
