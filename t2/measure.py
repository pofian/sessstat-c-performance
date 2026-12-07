#!/usr/bin/env python3

import csv
import statistics
import subprocess
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parent.parent
CODE = ROOT / "code"
OUTPUT = Path(__file__).resolve().parent
BINARY = CODE / "sessstat"
GENERATOR = CODE / "gen"
DATA = OUTPUT / "workload.log"
CSV_OUTPUT = OUTPUT / "measurements.csv"
PLOT_OUTPUT = OUTPUT / "scaling.png"
CORE = "1"
RUNS = 5
PATH_COUNT = 4000

WORKLOADS = [
    ("Unique_Clients", 400000, 5000),
    ("Unique_Clients", 400000, 20000),
    ("Unique_Clients", 400000, 80000),
    ("Total_Requests", 100000, 20000),
    ("Total_Requests", 200000, 20000),
    ("Total_Requests", 400000, 20000),
]


def run(command, *, stdout=None):
    subprocess.run(command, check=True, stdout=stdout)


def generate_data(lines, keys):
    with DATA.open("w", encoding="utf-8") as generated:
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

    generate_data(lines, keys)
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


def write_csv(samples):
    with CSV_OUTPUT.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(
            csv_file,
            fieldnames=["experiment", "lines", "keys", "run", "elapsed_s"],
        )
        writer.writeheader()
        writer.writerows(samples)


def plot_results(samples):
    figure, axes = plt.subplots(1, 2, figsize=(11, 5))

    scenarios = [
        ("Unique_Clients", "keys", "Distinct clients (keys)"),
        ("Total_Requests", "lines", "Requests (lines)"),
    ]

    for axis, (experiment, varied_field, x_label) in zip(axes, scenarios):
        groups = {}
        for sample in samples:
            if sample["experiment"] == experiment:
                groups.setdefault(sample[varied_field], []).append(sample["elapsed_s"])

        x_values = np.array(sorted(groups), dtype=float)
        medians = np.array(
            [statistics.median(groups[x]) for x in x_values],
            dtype=float,
        )
        minimums = np.array([min(groups[x]) for x in x_values], dtype=float)
        maximums = np.array([max(groups[x]) for x in x_values], dtype=float)
        errors = np.vstack((medians - minimums, maximums - medians))

        exponent, log_intercept = np.polyfit(np.log(x_values), np.log(medians), 1)
        fitted = np.exp(log_intercept) * x_values**exponent

        axis.errorbar(
            x_values,
            medians,
            yerr=errors,
            fmt="o",
            capsize=4,
            label="Median (min-max)",
        )
        axis.plot(
            x_values,
            fitted,
            "--",
            label=f"Log-log fit: exponent = {exponent:.3f}",
        )
        axis.set_xscale("log")
        axis.set_yscale("log")
        axis.set_xlabel(x_label)
        axis.set_ylabel("Wall time (seconds)")
        axis.set_title(experiment)
        axis.grid(True, which="both", linestyle=":", alpha=0.5)
        axis.legend()
        print(f"{experiment}: fitted exponent = {exponent:.3f}")

    figure.suptitle(f"Baseline scaling ({RUNS} runs per point, CPU {CORE})")
    figure.tight_layout()
    figure.savefig(str(PLOT_OUTPUT), dpi=180)
    plt.close(figure)


def main():
    if not BINARY.is_file() or not GENERATOR.is_file():
        raise FileNotFoundError(
            f"Expected baseline executable {BINARY} and generator {GENERATOR}"
        )

    OUTPUT.mkdir(parents=True, exist_ok=True)
    all_samples = []
    try:
        for experiment, lines, keys in WORKLOADS:
            all_samples.extend(measure(experiment, lines, keys))
    finally:
        DATA.unlink(missing_ok=True)

    write_csv(all_samples)
    plot_results(all_samples)
    print(f"Saved measurements to {CSV_OUTPUT}")
    print(f"Saved figure to {PLOT_OUTPUT}")


if __name__ == "__main__":
    main()
