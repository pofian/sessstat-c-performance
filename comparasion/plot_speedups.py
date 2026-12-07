#!/usr/bin/env python3

import csv
import statistics
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = Path(__file__).resolve().parent
OUTPUT_CSV = OUTPUT_DIR / "versions_speedups.csv"
OUTPUT_PLOT = OUTPUT_DIR / "versions_speedups.png"
LINES = 400000
KEYS = 20000


def read_rows(relative_path):
    path = ROOT / relative_path
    if not path.is_file():
        raise FileNotFoundError(f"Missing measurements file: {path}")
    with path.open(newline="", encoding="utf-8") as csv_file:
        return list(csv.DictReader(csv_file))


def select_samples(rows, predicate, source):
    samples = [
        float(row["elapsed_s"])
        for row in rows
        if predicate(row)
    ]
    if not samples:
        raise ValueError(f"No matching measurements in {source}")
    return samples


def by_workload(experiment):
    return lambda row: (
        row["experiment"] == experiment
        and int(row["lines"]) == LINES
        and int(row["keys"]) == KEYS
    )


def summarize(samples):
    minimum = min(samples)
    median = statistics.median(samples)
    maximum = max(samples)
    spread = (maximum - minimum) / median * 100
    return minimum, median, maximum, spread


def load_versions():
    versions = []

    definitions = [
        (
            "T2 baseline",
            "t2/measurements.csv",
            by_workload("Total_Requests"),
            "400k requests, 20k clients",
            "CPU 1",
        ),
        (
            "T3 buffered reader",
            "t3/measurements.csv",
            by_workload("Total_Requests"),
            "400k requests, 20k clients",
            "CPU 1",
        ),
        (
            "T4 buffered reader + manual parser",
            "t4/measurements.csv",
            by_workload("Total_Requests"),
            "400k requests, 20k clients",
            "CPU 1",
        ),
    ]

    for label, relative_path, predicate, workload, affinity in definitions:
        rows = read_rows(relative_path)
        samples = select_samples(rows, predicate, relative_path)
        versions.append(
            {
                "version": label,
                "source_csv": relative_path,
                "workload": workload,
                "affinity": affinity,
                "threads": 1,
                "samples": samples,
            }
        )

    t5_path = "t5/measurements.csv"
    t5_rows = read_rows(t5_path)
    t5_samples = select_samples(t5_rows, lambda row: row["variant"] == "T5", t5_path)
    versions.append(
        {
            "version": "T5 buffered reader + top-10",
            "source_csv": t5_path,
            "workload": "400k requests, 20k clients",
            "affinity": "CPU 1",
            "threads": 1,
            "samples": t5_samples,
        }
    )

    t6_path = "t6/measurements.csv"
    t6_rows = read_rows(t6_path)
    for variant, label, cpus, threads in (
        ("T6-4", "T6 parallel, 4 threads", "CPUs 0-3", 4),
        ("T6-8", "T6 parallel, 8 threads", "CPUs 0-7", 8),
    ):
        samples = select_samples(
            t6_rows, lambda row, key=variant: row["variant"] == key, t6_path
        )
        versions.append(
            {
                "version": label,
                "source_csv": t6_path,
                "workload": "400k requests, 20k clients",
                "affinity": cpus,
                "threads": threads,
                "samples": samples,
            }
        )

    lower_bound_path = "t5/measurements.csv"
    lower_bound_samples = select_samples(
        t5_rows,
        lambda row: row["variant"] == "lower_bound",
        lower_bound_path,
    )
    versions.append(
        {
            "version": "Lower bound (wc -l)",
            "source_csv": lower_bound_path,
            "workload": "400k requests, 20k clients",
            "affinity": "CPU 1",
            "threads": 1,
            "samples": lower_bound_samples,
        }
    )

    return versions


def write_summary(versions, baseline_median):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    fields = [
        "version",
        "source_csv",
        "workload",
        "threads",
        "cpu_affinity",
        "runs",
        "min_s",
        "median_s",
        "max_s",
        "spread_percent",
        "speedup_vs_T2",
    ]
    with OUTPUT_CSV.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fields)
        writer.writeheader()
        for version in versions:
            minimum, median, maximum, spread = summarize(version["samples"])
            writer.writerow(
                {
                    "version": version["version"],
                    "source_csv": version["source_csv"],
                    "workload": version["workload"],
                    "threads": version["threads"],
                    "cpu_affinity": version["affinity"],
                    "runs": len(version["samples"]),
                    "min_s": f"{minimum:.6f}",
                    "median_s": f"{median:.6f}",
                    "max_s": f"{maximum:.6f}",
                    "spread_percent": f"{spread:.2f}",
                    "speedup_vs_T2": f"{baseline_median / median:.2f}",
                }
            )


def make_plot(versions, baseline_median):
    labels = [version["version"] for version in versions]
    medians = []
    minimums = []
    maximums = []
    speedups = []
    min_speedups = []
    max_speedups = []

    for version in versions:
        minimum, median, maximum, _ = summarize(version["samples"])
        medians.append(median)
        minimums.append(minimum)
        maximums.append(maximum)
        speedups.append(baseline_median / median)
        min_speedups.append(baseline_median / maximum)
        max_speedups.append(baseline_median / minimum)

    positions = np.arange(len(versions))
    figure, (time_axis, speedup_axis) = plt.subplots(
        2, 1, figsize=(13, 9), sharex=True, gridspec_kw={"height_ratios": [1, 1]}
    )

    time_axis.errorbar(
        positions,
        medians,
        yerr=[
            np.asarray(medians) - np.asarray(minimums),
            np.asarray(maximums) - np.asarray(medians),
        ],
        fmt="o",
        capsize=4,
        color="C0",
    )
    time_axis.set_yscale("log")
    time_axis.set_ylabel("Median wall time (s, log scale)")
    time_axis.set_title("Measured versions on the common 400k-request workload")
    time_axis.grid(True, which="both", linestyle=":", alpha=0.5)

    speedup_axis.errorbar(
        positions,
        speedups,
        yerr=[
            np.asarray(speedups) - np.asarray(min_speedups),
            np.asarray(max_speedups) - np.asarray(speedups),
        ],
        fmt="o",
        capsize=4,
        color="C1",
    )
    speedup_axis.axhline(1.0, color="gray", linestyle="--", linewidth=1)
    speedup_axis.set_yscale("log")
    speedup_axis.set_ylabel("Speedup vs T2 baseline")
    speedup_axis.set_xticks(positions, labels, rotation=20, ha="right")
    speedup_axis.grid(True, axis="y", linestyle=":", alpha=0.5)
    for position, speedup in zip(positions, speedups):
        speedup_axis.annotate(
            f"{speedup:.2f}x",
            (position, speedup),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            fontsize=8,
        )

    figure.tight_layout()
    figure.savefig(OUTPUT_PLOT, dpi=180)
    plt.close(figure)


def main():
    versions = load_versions()
    baseline = next(
        version for version in versions if version["version"] == "T2 baseline"
    )
    baseline_median = statistics.median(baseline["samples"])

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    write_summary(versions, baseline_median)
    make_plot(versions, baseline_median)

    print(f"Reference: T2 baseline median = {baseline_median:.6f} s")
    for version in versions:
        median = statistics.median(version["samples"])
        print(
            f"{version['version']}: median={median:.6f} s, "
            f"speedup={baseline_median / median:.2f}x "
            f"({len(version['samples'])} runs)"
        )
    print(f"Saved summary to {OUTPUT_CSV}")
    print(f"Saved plot to {OUTPUT_PLOT}")
    print("T0 is omitted; T2 is the sole baseline reference.")
    print("T1 is omitted: it has no repeated measurements.csv data.")


if __name__ == "__main__":
    main()
