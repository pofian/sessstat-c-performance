# EP Homework - Log Parser

Two programs:

| file             | description                                         |
|---               | --------------------------------------------------- |
| `gen.c`          | generates a deterministic synthetic HTTP access log |
| `sessstat.c`     | the original program to optimise, **do not edit**   |
| `sessstat_opt.c` | a copy of `sessstat.c`; this is where you work      |

**Recommended**: keep the various optimized source files with the form 
`sessstat_<name>.c`, where name can be a simple ID or task number where 
the optimization was realized.

## Build and run

```bash
make                 # gen, sessstat (baseline), sessstat-opt (yours)
make data            # writes access.log (canonical dataset, ~28 MB)
make check           # both binaries must print the same sha256
make check SRC="sessstat_t1.c"  # you can change the source under test
# the makefile emits the `sessstat-opt` binary with your optimizations:
./sessstat-opt access.log
```

`make check` on the canonical dataset must print:

```
58f742a4a401a067ebace4c1a33f72694b7f1f6769d0f039729de3d51bbf61af
```

for both binaries. `sessstat_opt.c` starts out as an exact copy, so this passes
before you touch anything. **If the digest ever differs, your version is wrong**,
regardless of how fast it is.

## The dataset

```
./gen --lines 400000 --keys 20000 --paths 4000 > access.log
```

* `--lines`  number of requests (log lines)
* `--keys`   number of distinct clients; client ids are drawn uniformly
* `--paths`  number of distinct URL paths
* `--seed`   seed (default 1234; the same arguments always give the same file)
* `--skew`   `1.0` = uniform clients; larger values make a few clients dominate

The generator is integer-only for the default `--skew 1.0`, so the file is
byte-identical on any x86-64 machine. If you change `--seed`, `--lines`,
`--keys` or `--paths` you get a different file **and a different digest** - the
digest above is only for the canonical arguments.

Limits: at most 262144 distinct clients (`MAX_KEYS` in `sessstat.c`).

## Timing on your machine

The canonical dataset takes roughly 10s for the baseline on a fast desktop and
considerably longer on a VM. If one run of the baseline is outside
30-100s, scale `--lines` and `--keys` **together** (keep `--keys = --lines/20`)
and say so in your report. Use the canonical dataset for the digest check!
