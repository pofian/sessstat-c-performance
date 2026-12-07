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
T5_BINARY = CODE / "sessstat-opt"
T6_BINARY = CODE / "sessstat-t6"
CSV_OUTPUT = OUTPUT / "measurements.csv"
PLOT_OUTPUT = OUTPUT / "comparison.png"
RUNS = 20

VARIANTS = [
    ("T5", T5_BINARY, "0", None),
    ("T6-4", T6_BINARY, "0-3", "4"),
    ("T6-8", T6_BINARY, "0-7", "8"),
]


def run(command):
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)


def command_for(binary, cpus, thread_count):
    command = ["taskset", "-c", cpus]
    if thread_count is not None:
        command.extend(["env", f"SESSSTAT_THREADS={thread_count}"])
    command.extend([str(binary), str(DATA)])
    return command


def summarize(samples):
    minimum = min(samples)
    median = statistics.median(samples)
    maximum = max(samples)
    spread = (maximum - minimum) / median * 100
    return minimum, median, maximum, spread


def plot_results(samples):
    labels = {
        "T5": "T5 (1 thread, CPU 0)",
        "T6-4": "T6 parallel (4 threads, CPUs 0-3)",
        "T6-8": "T6 parallel (8 threads, CPUs 0-7)",
    }
    figure, axis = plt.subplots(figsize=(9, 5))

    for index, label in enumerate(labels):
        group_samples = samples[label]
        x = float(index)
        jitter = np.linspace(-0.08, 0.08, len(group_samples))
        minimum, median, maximum, _ = summarize(group_samples)
        axis.scatter(
            x + jitter, group_samples,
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

    axis.set_xticks(range(len(labels)), list(labels.values()))
    axis.set_ylabel("Wall time (seconds)")
    axis.set_title("T5 vs T6 parallel with workers pinned to selected CPUs")
    axis.grid(True, linestyle=":", alpha=0.5)
    axis.legend()
    figure.tight_layout()
    figure.savefig(str(PLOT_OUTPUT), dpi=180)
    plt.close(figure)


def main():
    if not DATA.is_file() or not T5_BINARY.is_file() or not T6_BINARY.is_file():
        raise FileNotFoundError(f"Expected {DATA}, {T5_BINARY}, and {T6_BINARY}")

    OUTPUT.mkdir(parents=True, exist_ok=True)
    for _, binary, cpus, thread_count in VARIANTS:
        run(command_for(binary, cpus, thread_count))

    samples = {label: [] for label, _, _, _ in VARIANTS}
    for run_number in range(1, RUNS + 1):
        shift = (run_number - 1) % len(VARIANTS)
        order = VARIANTS[shift:] + VARIANTS[:shift]
        for label, binary, cpus, thread_count in order:
            command = command_for(binary, cpus, thread_count)
            started = time.perf_counter()
            run(command)
            elapsed = time.perf_counter() - started
            samples[label].append(elapsed)
            print(f"{label}: run {run_number}/{RUNS}: {elapsed:.6f} s")

    with CSV_OUTPUT.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(["variant", "run", "elapsed_s"])
        for label, _, _, _ in VARIANTS:
            writer.writerows(
                (label, run_number, elapsed)
                for run_number, elapsed in enumerate(samples[label], start=1)
            )

    plot_results(samples)
    medians = {}
    for label, _, _, _ in VARIANTS:
        minimum, median, maximum, spread = summarize(samples[label])
        medians[label] = median
        print(
            f"{label}: min={minimum:.6f} s, median={median:.6f} s, "
            f"max={maximum:.6f} s, spread={spread:.2f}%"
        )
    print(f"Speedup T6 parallel-4 vs T5: {medians['T5'] / medians['T6-4']:.2f}x")
    print(f"Speedup T6 parallel-8 vs T5: {medians['T5'] / medians['T6-8']:.2f}x")
    print(f"Saved measurements to {CSV_OUTPUT}")
    print(f"Saved figure to {PLOT_OUTPUT}")


if __name__ == "__main__":
    main()
