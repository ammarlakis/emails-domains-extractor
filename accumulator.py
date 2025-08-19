from __future__ import annotations

import heapq
import os
import tempfile
import threading
from pathlib import Path
from typing import Iterable, Iterator, List, Optional


class DomainAccumulator:
    """Accumulate domains in memory or on disk with low memory usage.

    Modes:
    - memory: keep a Python set in RAM and sort at the end (fast, uses memory)
    - disk: bucket domains into N temp files; per-bucket dedup+sort; then k-way merge
    """

    def __init__(
        self,
        mode: str = "memory",
        temp_dir: Optional[Path] = None,
        buckets: int = 16,
    ) -> None:
        self.mode = mode
        if self.mode not in {"memory", "disk"}:
            raise ValueError("mode must be 'memory' or 'disk'")
        self._set = set() if self.mode == "memory" else None

        self._tmp_root: Optional[tempfile.TemporaryDirectory[str]] = None
        self._dir: Optional[Path] = None
        self._bucket_files: List[Path] = []
        self._locks: List[threading.Lock] = []

        if self.mode == "disk":
            self._tmp_root = tempfile.TemporaryDirectory(dir=str(temp_dir) if temp_dir else None)
            self._dir = Path(self._tmp_root.name)
            self._dir.mkdir(parents=True, exist_ok=True)
            buckets = max(2, int(buckets))
            self._locks = [threading.Lock() for _ in range(buckets)]
            for i in range(buckets):
                p = self._dir / f"bucket_{i}.txt"
                p.touch()
                self._bucket_files.append(p)

    def _bucket_index(self, s: str) -> int:
        # Deterministic hashing across processes within a run: use stable hash
        return (hash(s) & 0x7FFFFFFF) % len(self._bucket_files)

    def add(self, items: Iterable[str]) -> None:
        if self.mode == "memory":
            self._set.update(items)  # type: ignore[arg-type]
            return
        # Disk mode: append to bucket files (thread-safe)
        for s in items:
            if not s:
                continue
            idx = self._bucket_index(s)
            lock = self._locks[idx]
            path = self._bucket_files[idx]
            with lock:
                with path.open("a", encoding="utf-8") as f:
                    f.write(s)
                    f.write("\n")

    def _iter_sorted_unique_bucket(self, path: Path) -> Iterator[str]:
        seen = set()
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                if s in seen:
                    continue
                seen.add(s)
        for s in sorted(seen):
            yield s

    def _merge_sorted_iters(self, iters: List[Iterator[str]]) -> Iterator[str]:
        # k-way merge using heapq.merge (already sorted), streaming
        for s in heapq.merge(*iters):
            yield s

    def finalize(self, output_path: Optional[Path] = None) -> List[str]:
        """Return sorted unique domains. If output_path is provided, stream-write there.

        Returns the list when in memory mode. In disk mode, returns [] if output_path
        is provided (to avoid loading everything into memory), otherwise returns the
        merged list (use with caution for large datasets).
        """
        if self.mode == "memory":
            result = sorted(self._set)  # type: ignore[arg-type]
            if output_path:
                Path(output_path).write_text("\n".join(result) + "\n", encoding="utf-8")
            return result

        assert self._dir is not None
        # Create sorted iterators per bucket
        iters: List[Iterator[str]] = []
        for p in self._bucket_files:
            iters.append(self._iter_sorted_unique_bucket(p))

        # Merge and optionally write to file
        if output_path:
            count = 0
            with Path(output_path).open("w", encoding="utf-8") as out:
                for s in self._merge_sorted_iters(iters):
                    out.write(s)
                    out.write("\n")
                    count += 1
            return []
        else:
            return list(self._merge_sorted_iters(iters))

    def cleanup(self) -> None:
        if self._tmp_root is not None:
            self._tmp_root.cleanup()

    def __enter__(self) -> "DomainAccumulator":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # type: ignore[override]
        self.cleanup()
