from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import List, Optional, Set
import threading

try:
    from tqdm import tqdm  # type: ignore
except Exception:  # pragma: no cover
    def tqdm(x, **kwargs):  # type: ignore
        return x


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fetch Gmail emails and list likely service domains.")
    p.add_argument("--query", default="", help="Gmail search query (default: empty = all)")
    p.add_argument("--label", action="append", dest="labels", help="Label ID/name to filter (repeatable)")
    p.add_argument("--max", type=int, default=0, help="Max messages to process (0 = no limit)")
    p.add_argument("--include-esp", action="store_true", help="Include ESP/system domains (sendgrid, mailgun, etc.)")
    p.add_argument("--save", type=Path, help="Save output to a file")
    p.add_argument("--include-spam", action="store_true", help="Include SPAM/TRASH")
    p.add_argument("--progress", action="store_true", help="Show progress bar while fetching")
    # Performance and memory controls
    p.add_argument("--mode", choices=["memory", "disk"], default="memory", help="Accumulation mode: memory (fast) or disk (low-memory)")
    p.add_argument("--temp-dir", type=Path, help="Directory for temp files in disk mode (default: system temp)")
    p.add_argument("--buckets", type=int, default=32, help="Number of temp buckets in disk mode (higher reduces per-bucket memory)")
    p.add_argument("--workers", type=int, default=8, help="Concurrent workers for fetching message metadata")
    p.add_argument("--page-size", type=int, default=500, help="Gmail list page size (max 500)")
    return p.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    # Lazy imports so that `--help` works without Google libraries installed
    from gmail_auth import SCOPES, get_gmail_service
    from gmail_fetch import (
        get_message_metadata,
        list_message_ids,
        estimate_message_count,
    )
    from extract_services import extract_domains_from_headers
    from accumulator import DomainAccumulator

    print("Authenticating...")
    service = get_gmail_service(SCOPES)

    # Thread-local Gmail service to ensure thread safety during concurrent fetches
    thread_local = threading.local()

    def get_thread_service():
        svc = getattr(thread_local, "service", None)
        if svc is None:
            svc = get_gmail_service(SCOPES)
            thread_local.service = svc
        return svc

    # Thread-safe logging that won't break tqdm's rendering
    def safe_write(msg: str) -> None:
        try:
            import tqdm as _tqdm_mod  # type: ignore
            _tqdm_mod.tqdm.write(msg, file=sys.stderr)  # type: ignore[attr-defined]
        except Exception:
            print(msg, file=sys.stderr)

    print("Listing messages...")
    ids_iter = list_message_ids(
        service,
        user_id="me",
        query=args.query or None,
        label_ids=args.labels,
        max_results=max(0, args.max),
        include_spam_trash=args.include_spam,
        page_size=args.page_size,
    )

    # Estimate total without exhausting the iterator
    try:
        est_total = estimate_message_count(
            service,
            user_id="me",
            query=args.query or None,
            label_ids=args.labels,
            include_spam_trash=args.include_spam,
        )
    except Exception:
        est_total = 0

    # Respect --max for progress total
    progress_total = est_total
    if est_total > 0 and args.max > 0:
        progress_total = min(est_total, args.max)

    processed = 0
    if progress_total > 0:
        print(f"Processing ~{progress_total} messages...")
    else:
        print("Processing messages...")

    def fetch_and_extract(msg_id: str) -> Set[str]:
        try:
            # Use a thread-local Gmail service; googleapiclient resources are not thread-safe
            meta = get_message_metadata(get_thread_service(), msg_id)
            payload = meta.get("payload", {}) if isinstance(meta, dict) else {}
            headers = payload.get("headers", []) if isinstance(payload, dict) else []
            return extract_domains_from_headers(headers, include_esp=args.include_esp)
        except Exception as e:  # log and continue
            safe_write(f"warn: failed to process message {msg_id}: {e}")
            return set()

    with DomainAccumulator(mode=args.mode, temp_dir=args.temp_dir, buckets=args.buckets) as acc:
        pending = set()
        max_inflight = max(1, args.workers * 8)

        iterator = ids_iter
        pbar = None
        pbar_lock = threading.Lock()
        if args.progress:
            pbar = tqdm(
                total=(progress_total or None),
                desc="Processing",
                unit="msg",
                unit_scale=True,
                dynamic_ncols=True,
            )

        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
            for msg_id in iterator:
                pending.add(ex.submit(fetch_and_extract, msg_id))
                # Throttle in-flight futures
                while len(pending) > max_inflight:
                    done = next(as_completed(pending))
                    domains = done.result()
                    if domains:
                        acc.add(domains)
                    processed += 1
                    if pbar:
                        with pbar_lock:
                            pbar.update(1)
                            # If estimate was too low, expand total dynamically
                            if pbar.total is not None and processed >= pbar.total:
                                pbar.total = processed + 100  # add headroom
                                pbar.refresh()
                    pending.remove(done)

            # Drain remaining
            for done in as_completed(pending):
                domains = done.result()
                if domains:
                    acc.add(domains)
                processed += 1
                if pbar:
                    with pbar_lock:
                        pbar.update(1)
                        if pbar.total is not None and processed >= pbar.total:
                            pbar.total = processed + 100
                            pbar.refresh()
            if pbar:
                pbar.close()

        # Finalize and output
        if args.mode == "disk" and args.save:
            acc.finalize(output_path=args.save)
            print(f"Saved domains to {args.save}")
            # Stream-print to stdout without loading into memory
            total = 0
            with args.save.open("r", encoding="utf-8") as f:
                for line in f:
                    s = line.rstrip("\n")
                    if s:
                        print(s)
                        total += 1
            print(f"\nTotal: {total} domains (disk mode)")
            return 0
        else:
            domains = acc.finalize()
            if args.save:
                args.save.write_text("\n".join(domains) + "\n")
                print(f"Saved {len(domains)} domains to {args.save}")
            for d in domains:
                print(d)
            print(f"\nTotal: {len(domains)} domains")
            return 0


if __name__ == "__main__":
    print("Starting...")
    raise SystemExit(main())
