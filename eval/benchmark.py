"""Benchmark crashcat ingestion throughput, peak traced memory, and DB size.

Usage:
    python eval/benchmark.py
    python eval/benchmark.py --n 60000
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
TESTS = ROOT / "tests"
for p in (SRC, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from crashcat.repository import CrashRepository
from synthetic import SPECS, _format_stack
import random


def generate_benchmark_file(path: Path, n: int, *, seed: int = 42) -> None:
    """Stream ``n`` synthetic crash reports to ``path`` without buffering them."""
    rng = random.Random(seed)
    num_specs = len(SPECS)
    with path.open("w", encoding="utf-8") as fh:
        for i in range(n):
            spec = SPECS[i % num_specs]
            use_renamed = (i % 10) >= 6
            release = "2.1.0" if use_renamed else "2.0.0"
            day = 1 + (i % 28)
            hour = i % 24
            minute = (i // 24) % 60
            stack = _format_stack(spec, rng, use_renamed=use_renamed)
            fh.write(
                f"=== report bench_{i:07d} ===\n"
                f"time: 2026-10-{day:02d}T{hour:02d}:{minute:02d}:00Z\n"
                f"release: {release}\n"
                f"user: u_{i % 5000}\n"
                f"device: Linux-x86_64 (JDK 21)\n"
                f"crashed: yes\n\n"
                f"{stack}\n\n"
            )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="benchmark",
        description="Benchmark crashcat ingest performance on synthetic reports.",
    )
    parser.add_argument(
        "--n",
        type=int,
        default=60_000,
        help="Number of synthetic reports to generate and ingest (default: 60000).",
    )
    args = parser.parse_args(argv)
    if args.n <= 0:
        print("error: --n must be a positive integer.", file=sys.stderr)
        return 1

    tmp_dir = Path(tempfile.mkdtemp(prefix="crashcat_bench_"))
    input_file = tmp_dir / f"bench_{args.n}.txt"
    db_file = tmp_dir / f"bench_{args.n}.db"

    generate_benchmark_file(input_file, args.n)

    with CrashRepository(db_file) as repo:
        tracemalloc.start()
        t0 = time.perf_counter()
        summary = repo.ingest_file(input_file)
        elapsed = time.perf_counter() - t0
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    db_size_mb = db_file.stat().st_size / (1024 * 1024)
    peak_mb = peak_bytes / (1024 * 1024)
    rate = summary.added / elapsed if elapsed > 0 else 0.0

    print(f"Reports requested:   {args.n:,}")
    print(f"Reports added:       {summary.added:,}")
    print(f"Issues created:      {summary.total_issues}")
    print(f"Elapsed (s):         {elapsed:.3f}")
    print(f"Throughput (rep/s):  {rate:.1f}")
    print(f"Peak tracemalloc MB: {peak_mb:.2f}")
    print(f"DB size (MB):        {db_size_mb:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
