#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Timestamped, size-limited serial logger (pyserial). Survives USB unplug / re-plug, and never toggles DTR/RTS
(a D1 mini resets when DTR/RTS pulse). Writes

  <out>            every line, prefixed with the host time `YYYY-MM-DD HH:MM:SS.mmm `, rotated at --max-bytes (keeps --backups files)
  <events>         optional, long-lived: boot, status, warning, error and reset lines only (rotated at --events-max)

Usage:  serial_log.py --port /dev/ttyUSB0 --out log/serial.log [--events log/events.log] [--max-bytes 5000000]
Stdlib + pyserial.  Stop with SIGTERM / Ctrl-C."""
import argparse
import os
import re
import signal
import sys
import time
from datetime import datetime

try:
    import serial
except ImportError:
    sys.exit("serial_log.py needs pyserial (it is part of an ESPHome virtualenv)")

ANSI = re.compile(rb"\x1b\[[0-9;]*m")
# lines worth keeping for weeks: component results that are merely expected rejections are NOT among them
EVENT = re.compile(r"### serial_log|\]: ST up=|\]: BOOT |PLANNED_RESTART|\[E\]\[(?!json)|\[W\]\[(?!rf_bridge)|rst cause|"
                   r"Fatal exception|Exception \(|ets_main|Soft WDT|Hard WDT|MISMATCH|ets Jan|Guru|epc1|"
                   r"\[W\]\[rf_bridge[^\]]*\]: (?!tx |config: |tx/result|config/result)")


class Rotating:
    def __init__(self, path, max_bytes, backups):
        self.path, self.max, self.backups = path, max_bytes, backups
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.f = open(path, "ab")
        self.size = self.f.tell()

    def write(self, data):
        if self.size + len(data) > self.max:
            self.f.close()
            for i in range(self.backups - 1, 0, -1):
                if os.path.exists("%s.%d" % (self.path, i)):
                    os.replace("%s.%d" % (self.path, i), "%s.%d" % (self.path, i + 1))
            os.replace(self.path, self.path + ".1")
            self.f = open(self.path, "ab")
            self.size = 0
        self.f.write(data)
        self.f.flush()
        self.size += len(data)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-bytes", type=int, default=5_000_000)
    ap.add_argument("--backups", type=int, default=5)
    ap.add_argument("--events")
    ap.add_argument("--events-max", type=int, default=2_000_000)
    ap.add_argument("--echo", action="store_true", help="also print lines to stdout")
    a = ap.parse_args()
    out = Rotating(a.out, a.max_bytes, a.backups)
    ev = Rotating(a.events, a.events_max, 3) if a.events else None
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))

    def emit(raw):
        raw = ANSI.sub(b"", raw.rstrip(b"\r\n"))
        now = datetime.now()
        stamp = now.strftime("%Y-%m-%d %H:%M:%S.") + "%03d " % (now.microsecond // 1000)
        line = stamp.encode() + raw.replace(b"\r", b"\\r") + b"\n"
        out.write(line)
        if ev and EVENT.search(line.decode("latin-1")):
            ev.write(line)
        if a.echo:
            sys.stdout.write(line.decode("utf-8", "replace"))
            sys.stdout.flush()

    note = lambda m: emit(("### serial_log: " + m).encode())
    note("started pid %d port %s" % (os.getpid(), a.port))
    while not stop:
        try:
            s = serial.Serial()
            s.port, s.baudrate, s.timeout = a.port, a.baud, 0.5
            s.dtr = False
            s.rts = False  # set before open(): keeps the auto-reset circuit quiet
            s.open()
        except (serial.SerialException, OSError) as e:
            note("cannot open %s: %s" % (a.port, e))
            for _ in range(10):
                if stop:
                    break
                time.sleep(0.5)
            continue
        note("port open")
        buf = b""
        try:
            while not stop:
                chunk = s.read(4096)
                if not chunk:
                    continue
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    emit(line)
                if len(buf) > 8192:  # a line without newline: do not grow forever
                    emit(buf)
                    buf = b""
        except (serial.SerialException, OSError) as e:
            note("serial error: %s" % e)
        finally:
            try:
                s.close()
            except Exception:
                pass
    note("stopped")


if __name__ == "__main__":
    main()
