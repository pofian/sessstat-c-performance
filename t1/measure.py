#!/usr/bin/env python3

import re
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
CODE = ROOT / "code"
OUTPUT = Path(__file__).resolve().parent
BINARY = CODE / "sessstat"
DATA = CODE / "access.log"
CORE = "1"
STRACE_SECONDS = 10


def run(command, *, stdout=None, stderr=None, timeout=None, check=True):
    return subprocess.run(
        command,
        stdout=stdout,
        stderr=stderr,
        timeout=timeout,
        check=check,
    )


def run_strace():
    output = OUTPUT / "syscalls.txt"
    command = [
        "timeout",
        "--signal=INT",
        "--kill-after=5s",
        f"{STRACE_SECONDS}s",
        "strace",
        "-c",
        "-o",
        str(output),
        "taskset",
        "-c",
        CORE,
        str(BINARY),
        str(DATA),
    ]
    result = subprocess.run(
        command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
    )
    if result.returncode not in (0, 124):
        raise subprocess.CalledProcessError(result.returncode, command)


def parse_wall_seconds(value):
    parts = [float(part) for part in value.split(":")]
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds


def print_time_summary(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    wall_match = re.search(
        r"Elapsed \(wall clock\) time \(h:mm:ss or m:ss\):\s*(\S+)", text
    )
    system_match = re.search(r"System time \(seconds\):\s*([\d.]+)", text)
    if not wall_match or not system_match:
        print(f"Could not parse wall/system time; see {path}")
        return

    wall = parse_wall_seconds(wall_match.group(1))
    system = float(system_match.group(1))
    print(f"Wall: {wall:.2f} s; system: {system:.2f} s; "
          f"kernel fraction: {system / wall * 100:.1f}%")


def main():
    if not BINARY.is_file() or not DATA.is_file():
        raise FileNotFoundError(f"Expected {BINARY} and {DATA}; build and generate data first.")

    OUTPUT.mkdir(parents=True, exist_ok=True)

    warmup = ["taskset", "-c", CORE, str(BINARY), str(DATA)]
    run(warmup, stdout=subprocess.DEVNULL)

    time_file = OUTPUT / "time.txt"
    with time_file.open("w", encoding="utf-8") as log:
        run(
            ["/usr/bin/time", "-v", "taskset", "-c", CORE, str(BINARY), str(DATA)],
            stdout=subprocess.DEVNULL,
            stderr=log,
        )
    print_time_summary(time_file)

    run_strace()

    print(f"Measurement files written to {OUTPUT}")


if __name__ == "__main__":
    main()
