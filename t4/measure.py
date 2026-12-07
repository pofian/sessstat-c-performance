#!/usr/bin/env python3

import csv
import re
import statistics
import subprocess
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parent.parent
CODE = ROOT / "code"
OUTPUT = Path(__file__).resolve().parent
BINARY = CODE / "sessstat-opt"
GENERATOR = CODE / "gen"
DATA = OUTPUT / "workload.log"
PROFILE_DATA = CODE / "access.log"
CALLGRIND_DATA = OUTPUT / "profile.log"
CALLGRIND_OUTPUT = OUTPUT / "callgrind.out"
PERF_DATA = OUTPUT / "perf.data"
BASELINE_DATA = ROOT / "t2" / "measurements.csv"
BUFFERED_DATA = ROOT / "t3" / "measurements.csv"
CSV_OUTPUT = OUTPUT / "measurements.csv"
CALLS_OUTPUT = OUTPUT / "parser_calls.csv"
PLOT_OUTPUT = OUTPUT / "scaling.png"
PROFILE_SELF_OUTPUT = OUTPUT / "profile-self.txt"
PERF_STAT_OUTPUT = OUTPUT / "perf-stat.txt"
PERF_REPORT_OUTPUT = OUTPUT / "perf-report.txt"
CORE = "1"
RUNS = 5
PATH_COUNT = 4000
PROFILE_LINES = 50000
PROFILE_SECONDS = 10

WORKLOADS = [
    ("Unique_Clients", 400000, 5000),
    ("Unique_Clients", 400000, 20000),
    ("Unique_Clients", 400000, 80000),
    ("Total_Requests", 100000, 20000),
    ("Total_Requests", 200000, 20000),
    ("Total_Requests", 400000, 20000),
]


def run(command, *, stdout=None, stderr=None, check=True):
    return subprocess.run(
        command,
        check=check,
        stdout=stdout,
        stderr=stderr,
    )


def generate_data(path, lines, keys):
    with path.open("w", encoding="utf-8") as generated:
        run(
            [
                str(GENERATOR),
                "--lines",
                str(lines),
                "--keys",
                str(keys),
                "--paths",
                str(PATH_COUNT),
            ],
            stdout=generated,
        )


def measure(experiment, lines, keys):
    samples = []

    generate_data(DATA, lines, keys)
    command = ["taskset", "-c", CORE, str(BINARY), str(DATA)]
    run(command, stdout=subprocess.DEVNULL)

    for run_number in range(1, RUNS + 1):
        started = time.perf_counter()
        run(command, stdout=subprocess.DEVNULL)
        elapsed = time.perf_counter() - started

        samples.append(
            {
                "experiment": experiment,
                "lines": lines,
                "keys": keys,
                "run": run_number,
                "elapsed_s": elapsed,
            }
        )
        print(
            f"{experiment}: lines={lines}, keys={keys}, "
            f"run={run_number}/{RUNS}: {elapsed:.3f} s"
        )

    return samples


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as csv_file:
        return list(csv.DictReader(csv_file))


def write_measurements(samples):
    with CSV_OUTPUT.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(
            csv_file,
            fieldnames=["experiment", "lines", "keys", "run", "elapsed_s"],
        )
        writer.writeheader()
        writer.writerows(samples)


def summarize(samples, experiment, varied_field):
    groups = {}
    for sample in samples:
        if sample["experiment"] == experiment:
            x_value = int(sample[varied_field])
            groups.setdefault(x_value, []).append(float(sample["elapsed_s"]))

    x_values = np.array(sorted(groups), dtype=float)
    medians = np.array(
        [statistics.median(groups[x]) for x in x_values],
        dtype=float,
    )
    minimums = np.array([min(groups[x]) for x in x_values], dtype=float)
    maximums = np.array([max(groups[x]) for x in x_values], dtype=float)
    return x_values, medians, minimums, maximums


def plot_results(samples):
    versions = [
        ("Baseline", read_csv(BASELINE_DATA), "tab:blue", "-"),
        ("Buffered read", read_csv(BUFFERED_DATA), "tab:orange", "--"),
        ("Buffered read + manual parser", samples, "tab:green", ":"),
    ]
    scenarios = [
        ("Unique_Clients", "keys", "Distinct clients (keys)"),
        ("Total_Requests", "lines", "Requests (lines)"),
    ]
    figure, axes = plt.subplots(1, 2, figsize=(13, 5))

    for axis, (experiment, varied_field, x_label) in zip(axes, scenarios):
        for label, version_samples, color, style in versions:
            x_values, medians, minimums, maximums = summarize(
                version_samples, experiment, varied_field
            )
            exponent, log_intercept = np.polyfit(
                np.log(x_values), np.log(medians), 1
            )
            fitted = np.exp(log_intercept) * x_values**exponent
            errors = np.vstack((medians - minimums, maximums - medians))

            axis.errorbar(
                x_values,
                medians,
                yerr=errors,
                fmt="o",
                linestyle="none",
                color=color,
                capsize=4,
                label=f"{label} median (min-max)",
            )
            axis.plot(
                x_values,
                fitted,
                linestyle=style,
                color=color,
                label=f"{label} fit: exponent={exponent:.3f}",
            )
            print(f"{experiment} {label}: fitted exponent={exponent:.3f}")

        axis.set_xscale("log")
        axis.set_yscale("log")
        axis.set_xlabel(x_label)
        axis.set_ylabel("Wall time (seconds)")
        axis.set_title(experiment)
        axis.grid(True, which="both", linestyle=":", alpha=0.5)
        axis.legend(fontsize=8)

    figure.suptitle(f"T2 scaling across versions ({RUNS} runs per point, CPU {CORE})")
    figure.tight_layout()
    figure.savefig(PLOT_OUTPUT, dpi=180)
    plt.close(figure)


def profile_version():
    command = ["taskset", "-c", CORE, str(BINARY), str(PROFILE_DATA)]
    run(command, stdout=subprocess.DEVNULL)

    with (OUTPUT / "time.txt").open("w", encoding="utf-8") as log:
        run(
            ["/usr/bin/time", "-v", *command],
            stdout=subprocess.DEVNULL,
            stderr=log,
        )

    strace_file = OUTPUT / "syscalls.txt"
    strace_command = [
        "timeout",
        "--signal=INT",
        "--kill-after=5s",
        f"{PROFILE_SECONDS}s",
        "strace",
        "-c",
        "-o",
        str(strace_file),
        *command,
    ]
    result = run(
        strace_command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode not in (0, 124):
        raise subprocess.CalledProcessError(result.returncode, strace_command)

    run(
        [
            "perf",
            "stat",
            "-d",
            "-o",
            str(PERF_STAT_OUTPUT),
            "--",
            *command,
        ],
        stdout=subprocess.DEVNULL,
    )

    try:
        run(
            [
                "perf",
                "record",
                "-g",
                "-e",
                "cycles:u",
                "-o",
                str(PERF_DATA),
                "--",
                *command,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with PERF_REPORT_OUTPUT.open("w", encoding="utf-8") as report:
            run(
                [
                    "perf",
                    "report",
                    "--stdio",
                    "--no-children",
                    "--sort=symbol",
                    f"--dsos={BINARY.name}",
                    "-i",
                    str(PERF_DATA),
                ],
                stdout=report,
                stderr=subprocess.STDOUT,
            )
    finally:
        PERF_DATA.unlink(missing_ok=True)

    try:
        generate_data(CALLGRIND_DATA, PROFILE_LINES, PROFILE_LINES // 20)
        run(
            [
                "taskset",
                "-c",
                CORE,
                "valgrind",
                "--tool=callgrind",
                f"--callgrind-out-file={CALLGRIND_OUTPUT}",
                str(BINARY),
                str(CALLGRIND_DATA),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    finally:
        CALLGRIND_DATA.unlink(missing_ok=True)

    with PROFILE_SELF_OUTPUT.open("w", encoding="utf-8") as report:
        run(
            [
                "callgrind_annotate",
                "--inclusive=no",
                "--auto=yes",
                str(CALLGRIND_OUTPUT),
            ],
            stdout=report,
            stderr=subprocess.STDOUT,
        )


def callgrind_function_calls(profile, function):
    text = profile.read_text(encoding="utf-8", errors="replace")
    pattern = rf"cfn=\(\d+\) {re.escape(function)}[ \t]*\r?\n[ \t]*calls=(\d+)"
    return sum(int(match) for match in re.findall(pattern, text))


def write_parser_call_counts():
    rows = [
        {
            "version": "T3 buffered read",
            "input_lines": PROFILE_LINES,
            "sscanf_calls": callgrind_function_calls(
                ROOT / "t3" / "callgrind.out", "__isoc99_sscanf"
            ),
        },
        {
            "version": "T4 manual parser",
            "input_lines": PROFILE_LINES,
            "sscanf_calls": callgrind_function_calls(
                CALLGRIND_OUTPUT, "__isoc99_sscanf"
            ),
        },
    ]
    with CALLS_OUTPUT.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(
            csv_file,
            fieldnames=["version", "input_lines", "sscanf_calls"],
        )
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(f"{row['version']}: sscanf calls={row['sscanf_calls']}")


def main():
    required = [BINARY, GENERATOR, BASELINE_DATA, BUFFERED_DATA, PROFILE_DATA]
    missing = [path for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Required T4 inputs are missing: {missing}")

    OUTPUT.mkdir(parents=True, exist_ok=True)
    all_samples = []
    try:
        for experiment, lines, keys in WORKLOADS:
            all_samples.extend(measure(experiment, lines, keys))
    finally:
        DATA.unlink(missing_ok=True)

    write_measurements(all_samples)
    plot_results(all_samples)
    profile_version()
    write_parser_call_counts()
    print(f"Saved measurements to {CSV_OUTPUT}")
    print(f"Saved comparison figure to {PLOT_OUTPUT}")


if __name__ == "__main__":
    main()
