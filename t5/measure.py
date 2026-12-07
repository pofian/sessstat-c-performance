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
DATA = CODE / "access.log"
BINARY = CODE / "sessstat-opt"
T4_DATA = ROOT / "t4" / "measurements.csv"
CSV_OUTPUT = OUTPUT / "measurements.csv"
PLOT_OUTPUT = OUTPUT / "scaling.png"
CORE = "1"
RUNS = 10
TARGET_LINES = 400000
TARGET_KEYS = 20000


def run(command, *, stdout=None):
    subprocess.run(command, check=True, stdout=stdout)


def measure_bound():
    command = ["taskset", "-c", CORE, "wc", "-l", str(DATA)]
    run(command, stdout=subprocess.DEVNULL)
    samples = []

    for run_number in range(1, RUNS + 1):
        start = time.perf_counter()
        run(command, stdout=subprocess.DEVNULL)
        elapsed = time.perf_counter() - start
        samples.append(elapsed)
        print(f"lower bound: run {run_number}/{RUNS}: {elapsed:.6f} s")

    return samples


def measure_t5():
    command = ["taskset", "-c", CORE, str(BINARY), str(DATA)]
    run(command, stdout=subprocess.DEVNULL)
    samples = []

    for run_number in range(1, RUNS + 1):
        start = time.perf_counter()
        run(command, stdout=subprocess.DEVNULL)
        elapsed = time.perf_counter() - start
        samples.append(elapsed)
        print(f"T5: run {run_number}/{RUNS}: {elapsed:.6f} s")

    return samples


def summarize(samples):
    minimum = min(samples)
    median = statistics.median(samples)
    maximum = max(samples)
    spread = (maximum - minimum) / median * 100
    return minimum, median, maximum, spread


def read_t4_samples():
    samples = []
    with T4_DATA.open(newline="", encoding="utf-8") as csv_file:
        for row in csv.DictReader(csv_file):
            if (
                row["experiment"] == "Total_Requests"
                and int(row["lines"]) == TARGET_LINES
                and int(row["keys"]) == TARGET_KEYS
            ):
                samples.append(float(row["elapsed_s"]))
    if not samples:
        raise ValueError(f"No T4 measurements found for {TARGET_LINES} lines")
    return samples


def plot_results(lower_bound_samples, t5_samples, t4_samples):
    groups = [
        (f"Lower bound (n={len(lower_bound_samples)})", lower_bound_samples),
        (f"T5 (n={len(t5_samples)})", t5_samples),
        (f"T4 (n={len(t4_samples)})", t4_samples),
    ]
    figure, axis = plt.subplots(figsize=(8, 5))

    for index, (label, samples) in enumerate(groups):
        x = float(index)
        jitter = np.linspace(-0.08, 0.08, len(samples))
        minimum, median, maximum, _ = summarize(samples)
        axis.scatter(
            x + jitter,
            samples,
            alpha=0.65,
            label="Individual runs" if index == 0 else None,
        )
        axis.errorbar(
            x,
            median,
            yerr=[[median - minimum], [maximum - median]],
            fmt="D",
            capsize=5,
            color=f"C{index}",
            label="Median (min-max)" if index == 0 else None,
        )

    axis.set_xticks(range(len(groups)), [label for label, _ in groups])
    axis.set_yscale("log")
    axis.set_ylabel("Wall time (seconds, log scale)")
    axis.set_title(f"T5 performance comparison (CPU {CORE})")
    axis.grid(True, which="both", linestyle=":", alpha=0.5)
    axis.legend()
    figure.tight_layout()
    figure.savefig(str(PLOT_OUTPUT), dpi=180)
    plt.close(figure)


def main():
    if not DATA.is_file() or not BINARY.is_file() or not T4_DATA.is_file():
        raise FileNotFoundError(f"Expected {DATA}, {BINARY}, and {T4_DATA}")

    OUTPUT.mkdir(parents=True, exist_ok=True)
    lower_bound_samples = measure_bound()
    t5_samples = measure_t5()
    bound_min, bound_median, bound_max, bound_spread = summarize(lower_bound_samples)
    t5_min, t5_median, t5_max, t5_spread = summarize(t5_samples)
    t4_samples = read_t4_samples()
    t4_median = statistics.median(t4_samples)
    speedup = t4_median / t5_median
    headroom = t5_median / bound_median

    with CSV_OUTPUT.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(["variant", "run", "elapsed_s"])
        writer.writerows(
            ("lower_bound", run_number, elapsed)
            for run_number, elapsed in enumerate(lower_bound_samples, start=1)
        )
        writer.writerows(
            ("T5", run_number, elapsed)
            for run_number, elapsed in enumerate(t5_samples, start=1)
        )

    plot_results(lower_bound_samples, t5_samples, t4_samples)

    print(
        f"lower bound: min={bound_min:.6f} s, median={bound_median:.6f} s, "
        f"max={bound_max:.6f} s, spread={bound_spread:.2f}%"
    )
    print(
        f"T5: min={t5_min:.6f} s, median={t5_median:.6f} s, "
        f"max={t5_max:.6f} s, spread={t5_spread:.2f}%"
    )
    print(f"T4 median: {t4_median:.6f} s; T5 speedup over T4: {speedup:.2f}x")
    print(f"T5 headroom above floor: {headroom:.2f}x")
    print(f"Saved measurements to {CSV_OUTPUT}")
    print(f"Saved figure to {PLOT_OUTPUT}")


if __name__ == "__main__":
    main()
