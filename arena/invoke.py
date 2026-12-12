"""Run one adapter over arena events with measured latency, restart after a failed event, resume after a stop.

A failed event (timeout, adapter exit, bad line, wrong id) is written as an error row and later maps to flat in the
policy; the adapter is restarted for the next event. Too many failures in a row abort the run: that is a broken setup,
not a model decision.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from benchmark.run import read_adapter_line  # noqa: E402


def read_rows(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def run_events(command: list[str], env: dict, events: list[dict], out_path: Path, timeout_seconds: float,
               max_consecutive_failures: int = 20) -> int:
    """Append one row per event to out_path (resumes an exact prefix). Returns the number of error rows written."""
    out_path = Path(out_path)
    existing = read_rows(out_path)
    if [row["id"] for row in existing] != [event["id"] for event in events[:len(existing)]]:
        raise ValueError(f"existing rows are not an exact prefix of the events: {out_path}")
    pending = events[len(existing):]
    errors = sum("error" in row for row in existing)
    if not pending:
        return errors
    out_path.parent.mkdir(parents=True, exist_ok=True)
    process = None
    consecutive = 0

    def start():
        return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None, bufsize=0,
                                env={**os.environ, **env})

    def stop(proc):
        if proc is not None and proc.poll() is None:
            proc.kill()
        if proc is not None:
            proc.wait()
            for pipe in (proc.stdin, proc.stdout):
                if pipe is not None:
                    pipe.close()

    try:
        with out_path.open("a") as output:
            for event in pending:
                started = time.perf_counter()
                try:
                    if process is None or process.poll() is not None:
                        process = start()
                    process.stdin.write((json.dumps(event, allow_nan=False) + "\n").encode("utf-8"))
                    process.stdin.flush()
                    line = read_adapter_line(process.stdout, timeout_seconds, event["id"])
                    row = json.loads(line)
                    if row.get("id") != event["id"]:
                        raise ValueError("id mismatch")
                    row["latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
                    consecutive = 0
                except Exception as error:  # noqa: BLE001 - every failure becomes an error row
                    stop(process)
                    process = None
                    row = {"id": event["id"], "error": f"{type(error).__name__}: {str(error)[:160]}",
                           "latency_ms": round((time.perf_counter() - started) * 1000, 3)}
                    errors += 1
                    consecutive += 1
                output.write(json.dumps(row, sort_keys=True, allow_nan=False) + "\n")
                output.flush()
                os.fsync(output.fileno())
                if consecutive >= max_consecutive_failures:
                    raise RuntimeError(f"{consecutive} failed events in a row: {row['error']}")
    finally:
        stop(process)
    return errors


def run_sharded(command: list[str], env: dict, events: list[dict], out_path: Path, timeout_seconds: float, shards: int) -> int:
    """Split events round-robin over `shards` adapter processes; the merged file keeps the original event order."""
    out_path = Path(out_path)
    if shards <= 1:
        return run_events(command, env, events, out_path, timeout_seconds)
    parts = [events[i::shards] for i in range(shards)]
    files = [out_path.with_name(f"{out_path.stem}.s{i}.jsonl") for i in range(shards)]
    results, failures = [0] * shards, []

    def work(i):
        try:
            results[i] = run_events(command, env, parts[i], files[i], timeout_seconds)
        except BaseException as error:  # noqa: BLE001
            failures.append(error)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(shards)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if failures:
        raise failures[0]
    by_id = {row["id"]: row for file in files for row in read_rows(file)}
    if set(by_id) != {event["id"] for event in events}:
        raise ValueError("merged shards do not cover every event exactly once")
    with out_path.open("w") as output:
        for event in events:
            output.write(json.dumps(by_id[event["id"]], sort_keys=True, allow_nan=False) + "\n")
    return sum(results)
