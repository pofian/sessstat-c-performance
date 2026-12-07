#!/usr/bin/env python3

import csv
import statistics
import subprocess
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parent.parent
CODE = ROOT / "code"
OUTPUT = Path(__file__).resolve().parent
BINARY = CODE / "sessstat"
DATA = CODE / "access.log"
RUNS = 10
PINNED_CORES = ("0", "1", "5", "10", "11")
CSV_OUTPUT = OUTPUT / "measurements.csv"
PLOT_OUTPUT = OUTPUT / "baseline.png"


def run_command(command):
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)


def measure(binary, data, mode, cores, runs):
    samples = []

    for run in range(1, runs + 1):
        with tempfile.NamedTemporaryFile(mode="r+", encoding="utf-8") as timing:
            command = ["/usr/bin/time", "-f", "%e", "-o", timing.name]

            if cores is not None:
                command += ["taskset", "-c", str(cores)]

            command += [str(binary), str(data)]
            run_command(command)

            timing.seek(0)
            elapsed = float(timing.read().strip())

        samples.append((mode, run, elapsed))
        print(f"{mode}: run {run}/{runs}: {elapsed:.3f} s")

    return samples


def summary(samples):
    minimum = min(row[2] for row in samples)
    median = statistics.median(row[2] for row in samples)
    maximum = max(row[2] for row in samples)
    spread = (maximum - minimum) / median * 100
    return minimum, median, maximum, spread


def make_plot(csv_path, image_path):
    values = {}
    with csv_path.open(newline="", encoding="utf-8") as csv_file:
        for row in csv.DictReader(csv_file):
            values.setdefault(row["mode"], []).append(float(row["elapsed_s"]))

    modes = list(values)
    fig, ax = plt.subplots(figsize=(8, 5))
    rng = np.random.default_rng(1234)

    for i, mode in enumerate(modes, start=1):
        samples = np.array(values[mode])
        jitter = rng.uniform(-0.08, 0.08, size=len(samples))
        ax.scatter(i + jitter, samples, s=24, alpha=0.75)

        rows = [(mode, run + 1, value) for run, value in enumerate(samples)]
        minimum, median, maximum, spread = summary(rows)
        ax.text(
            i,
            0.96,
            f"min={minimum:.3f}s\nmed={median:.3f}s\n"
            f"max={maximum:.3f}s\nspread={spread:.1f}%",
            transform=ax.get_xaxis_transform(),
            ha="center",
            va="top",
            fontsize=8,
        )

    ax.set_xticks(range(1, len(modes) + 1), modes)
    ax.set_ylabel("Wall time (seconds)")
    ax.set_title("T0 baseline: 10 runs per mode")
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    fig.tight_layout()
    fig.savefig(image_path, dpi=180)
    plt.close(fig)


def main():
    modes = [("unpinned", None)] + [
        (f"taskset-{core}", core) for core in PINNED_CORES
    ]

    all_samples = []
    for mode, core in modes:
        warm_command = [str(BINARY), str(DATA)]
        if core is not None:
            warm_command = ["taskset", "-c", core] + warm_command
        run_command(warm_command)
        all_samples.extend(measure(BINARY, DATA, mode, core, RUNS))

    OUTPUT.mkdir(parents=True, exist_ok=True)
    with CSV_OUTPUT.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(["mode", "run", "elapsed_s"])
        writer.writerows(all_samples)

    make_plot(CSV_OUTPUT, PLOT_OUTPUT)

    print("\nSummary:")
    for mode, _ in modes:
        mode_samples = [row for row in all_samples if row[0] == mode]
        minimum, median, maximum, spread = summary(mode_samples)
        print(
            f"{mode}: min={minimum:.3f} s, median={median:.3f} s, "
            f"max={maximum:.3f} s, spread={spread:.2f}%"
        )


if __name__ == "__main__":
    main()
