# Sessstat: Measurement, Profiling, and Optimization

## Platform and methodology

Measurements were taken on bare metal: Intel Core i7-1255U (12th Gen, 12 logical CPUs), 6.5 MiB L2 cache and 12 MiB L3 cache, 16 GB RAM, Linux 7.0.0-44-generic, and GCC 13.3.0. The main results use the canonical dataset with 400,000 requests, 20,000 clients, and 4,000 paths.

Commands to build the project and generate the canonical dataset:

```sh
make -C code
code/gen --lines 400000 --keys 20000 --paths 4000 > code/access.log
```

The reference digest, verified for the single-threaded variants and T6:
`58f742a4a401a067ebace4c1a33f72694b7f1f6769d0f039729de3d51bbf61af`.
Measurement and verification commands are listed in each version's section.

## T0 — Baseline

Each mode had one warm-up run followed by 10 measurements. The figure is a strip/jitter plot; times are in seconds.

| Mode | Min | Median | Max | Spread |
|---|---:|---:|---:|---:|
| Unpinned | 7.160 | 7.230 | 7.840 | 9.41% |
| CPU 0 | 7.140 | 7.210 | 7.540 | 5.55% |
| CPU 1 | 7.030 | 7.160 | 7.250 | 3.07% |
| CPU 5 | 11.900 | 12.070 | 12.170 | 2.24% |
| CPU 10 | 11.880 | 12.075 | 12.240 | 2.98% |
| CPU 11 | 11.880 | 12.100 | 12.910 | 8.51% |

I chose a measurement resolution of **±5%**, slightly above the 3.07% spread measured on CPU 1. Pinning to CPUs 5, 10, and 11 shifted the median systematically to about 12.1 s, compared with 7.16 s on CPU 1. This difference is much larger than the spread and cannot be treated as random noise. Later comparisons therefore use CPU 1 and the same methodology.

Command: `python3 t0/measure.py`.

![T0: baseline measurements for each mode](t0/baseline.png)

## T1 — Cost investigation

On the baseline, `/usr/bin/time -v` measured 7.18 s wall, 1.48 s user, and 5.69 s system; system time accounts for **79.2% of wall time**. In the `strace -c` sample, stopped after 10 s, `read` made 1,081,724 of 1,081,899 calls (99.98%) and accounted for 99.94% of the reported syscall time. The `perf` profile's top symbols by self time were `main` (19.46%), `cmp_resp` (3.67%), and `read@plt` (1.22%). `perf stat` reported 48,403 page faults, 5,799,232 branch misses, and 37 context switches.

The original code read one byte per call:

```c
char c;
ssize_t r = read(fd, &c, 1);
```

The hypothesis was that calling `read` for every character caused the dominant kernel/syscall overhead. If all system time disappeared, Amdahl's law gives a hypothetical limit of `1 / (1 - 0.792) ≈ 4.81×`. This is the limit for removing that cost alone, not a promise for a change that may also reduce user-space work.

A low-cost candidate was to read blocks into a 64 KiB buffer and scan lines from memory. Before implementing it, the kernel-only Amdahl estimate suggested about 4–5× if the system-time fraction were eliminated; the measured change could exceed that estimate if it also reduced user-space work.

Commands:

```sh
/usr/bin/time -v taskset -c 1 code/sessstat code/access.log > /dev/null 2> t1/time.txt
timeout --signal=INT --kill-after=5s 10s strace -c -o t1/syscalls.txt taskset -c 1 code/sessstat code/access.log
perf stat -d -o t1/perf-stat.txt -- taskset -c 1 code/sessstat code/access.log > /dev/null 2>> t1/perf-stat.txt
perf record -g -e cycles:u -o t1/perf.data -- taskset -c 1 code/sessstat code/access.log
perf report --stdio --no-children --sort=symbol --dsos=sessstat -i t1/perf.data > t1/perf-report.txt
```

## T2 — Baseline scaling

I ran each point 5 times on CPU 1 and used log-log axes. For `Unique_Clients`, I fixed the number of lines at 400,000 and varied the number of clients; the fitted exponent is 0.006 and the medians are nearly constant. For `Total_Requests`, I fixed the number of clients at 20,000 and varied the request count; medians were 1.732 s, 3.501 s, and 7.166 s for 100k, 200k, and 400k requests, respectively, and the fitted exponent is 1.025. Runtime depends primarily on the number of requests, not the number of distinct keys, so processing each line dominates.

Command: `python3 t2/measure.py`.

![T2: baseline scaling with client and request counts](t2/scaling.png)

## T3 — Reducing read calls

I replaced byte-at-a-time input with a 64 KiB buffered reader in a separate source file. Correctness was checked with `make -C code -B check SRC=sessstat_t3_read.c`. At 400k requests, the median fell from 7.166 s (T2) to 0.409 s: **17.53×** faster; across all points the speedup was 15.51–17.56×.

The result exceeds the 4.81× Amdahl estimate calculated for eliminating system time alone. The change did not only remove kernel calls: it also reduced the user-space cost of the per-character loop. The T3 `/usr/bin/time` measurement fell to about 0.40 s wall, 0.33 s user, and 0.06 s system. After the change, `read` fell to 441 calls in the sample, and `sscanf` became the dominant Callgrind cost (38.60% of simulated instructions).

Commands: `make -C code -B check SRC=sessstat_t3_read.c`; `python3 t3/measure.py`.

![T3: baseline compared with buffered reading](t3/scaling.png)

## T4 — Reducing parsing cost

The post-T3 profile identified `sscanf` as a user-space hotspot. I kept the T3 reader and replaced `sscanf` with a manual parser, a change distinct from reducing syscalls. The theoretical estimate derived from Callgrind's share (38.60% of `Ir`) gives an idealized upper bound of `1 / (1 - 0.386) ≈ 1.63×`; the plausible range is therefore 1.0–1.63×, with a practical gain below the idealized ceiling because the remaining per-line work is unchanged.

On 50,000 lines, the call count fell from 50,000 to zero. At 400k requests, the median fell from 0.409 s (T3) to 0.326 s (T4), an incremental speedup of **1.25×**; across all points, speedup over T3 was 1.25–1.44×. This is within the predicted range and below the idealized ceiling, consistent with the parser leaving the rest of the per-line work intact. The post-T4 `perf` profile's top symbols were `main` (19.85%), `cmp_resp` (15.55%), and `parse_word` (9.47%): the parsing hotspot was reduced, and response ranking became a prominent remaining cost. The digest remained identical.

Commands: `make -C code -B check SRC=sessstat_t4_parse.c`; `python3 t4/measure.py`.

![T4: scaling comparison of baseline, T3, and T4](t4/scaling.png)

## T5 — Lower bound and optimization decision

I measured `wc -l` 10 times on CPU 1 as a lower bound: min 0.004431 s, median 0.004830 s, max 0.005741 s, and 27.11% spread. T5's median is 0.087740 s, so it is **18.17× above the lower bound**; compared with T4, T5 is 3.72× faster.

The T4 profile showed `cmp_resp` at 15.55% of samples, and the code sorted every response even though it reported only the top 10. The cheapest remaining idea was to keep only the best 10 in a fixed, sorted vector: low implementation cost, with at most 10 elements shifted for an insertion. The comparator's self-time share alone suggests a modest Amdahl limit (`1 / (1 - 0.1555) ≈ 1.18×`), but it does not capture the full cost of collecting and sorting the complete list. I implemented the change; the measured gain was 3.72× and the digest remained identical. I stopped further single-threaded optimization after this change: additional gains would require broader changes while the current implementation is already far below baseline.

Commands: `make -C code -B check SRC=sessstat_t5_top10.c`; `python3 t5/measure.py`.

![T5: T4, T5, and the lower bound](t5/scaling.png)

## Bonus — T6 parallel

I kept T5 single-threaded and created a separate C implementation using `pthread`: the file is mapped once and split into ranges; each thread builds local aggregates and a local top 10, then the results are merged. Assuming an estimated 75% of the work is parallelizable, Amdahl's law predicts 2.29× for 4 threads and 2.91× for 8.

For 400k requests and 20k clients, medians over 20 runs were 0.090794 s for T5, 0.050541 s for T6-4 (1.80× speedup), and 0.041453 s for T6-8 (2.19×). T6-8 has 28.96% spread, so the difference between 4 and 8 threads is not a robust conclusion. The speedup below the Amdahl estimate is consistent with serial merging, allocation and initialization of local tables, and thread startup/join costs. Logical CPUs 0–3 are SMT siblings on two physical cores, not four physical cores.

Commands and verification:

```sh
make -C code -B check-t6
taskset -c 0-3 env SESSSTAT_THREADS=4 code/sessstat-t6 code/access.log
taskset -c 0-7 env SESSSTAT_THREADS=8 code/sessstat-t6 code/access.log
python3 t6/measure.py
```

![T5 compared with T6 parallel using 4 and 8 threads](t6/comparison.png)

## Aggregate comparison

The graph aggregates measurements for the common workload (400k requests, 20k clients) and reports speedup relative to T2. T2 is the only baseline; the `wc -l` lower bound is shown separately.

Command: `python3 comparasion/plot_speedups.py`.

![Speedups of all versions relative to T2](comparasion/versions_speedups.png)
