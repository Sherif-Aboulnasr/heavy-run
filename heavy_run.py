#!/usr/bin/env python3
"""Schedule a bounded batch against a snapshot of free resources."""
import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor

LIMIT = 256
RESOURCES = ("cores", "ram_mb", "gpus")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    record = dict(pairs)
    require(len(record) == len(pairs), "duplicate JSON key")
    return record


def read_rows(data, group):
    rows = data[group]
    require(type(rows) is list and 0 < len(rows) <= LIMIT, f"expected 1–{LIMIT} {group}")
    worker = group == "machines"
    tags = "supports" if worker else "requires"
    required = {"id", tags, "cores", "ram_mb"}
    optional = {"gpus", "online", "age_s"} if worker else {"gpus", "priority"}
    if not worker:
        required.add("seconds")
    result = {}
    for index, row in enumerate(rows):
        where = f"{group}[{index}]"
        require(type(row) is dict and required <= row.keys() <= required | optional,
                f"{where} has missing or unknown fields")
        key = row["id"]
        require(type(key) is str and NAME.fullmatch(key) and key not in result,
                f"{where} has an invalid or duplicate id")
        labels = row[tags]
        require(type(labels) is list and len(labels) <= 32 and
                all(type(t) is str and NAME.fullmatch(t) for t in labels),
                f"{where} has invalid {tags}")
        if worker:
            require(type(row.get("online", True)) is bool, f"{where}.online must be boolean")
        for field in row.keys() - {"id", tags, "online"}:
            minimum = 0 if worker or field in {"priority", "gpus"} else 1
            value = row[field]
            require(type(value) is int and minimum <= value <= 10**9,
                    f"{where}.{field} must be an integer from {minimum} to 1000000000")
        result[key] = {"gpus": 0, **row, tags: set(labels)}
    return result


def obstacle(job, machine):
    if not machine.get("online", True):
        return "offline"
    if machine.get("age_s", 0) > 90:
        return "stale snapshot"
    missing = job["requires"] - machine["supports"]
    if missing:
        return "missing " + ", ".join(sorted(missing))
    short = [k for k in RESOURCES if job[k] > machine[k]]
    return "short on " + ", ".join(short) if short else None


def plan(data):
    """Stable priority order, then machine preference in input order. Pure function."""
    require(type(data) is dict and set(data) == {"machines", "jobs"},
            "expected machines and jobs")
    machines = read_rows(data, "machines")
    jobs = read_rows(data, "jobs")
    pending = sorted(jobs.values(), key=lambda j: j.get("priority", 100))
    now, active, schedule = 0, [], []
    while pending:
        waiting = []
        for job in pending:
            reasons = {}
            for name, machine in machines.items():
                why = obstacle(job, machine)
                if why:
                    reasons[name] = why
                    continue
                for k in RESOURCES:
                    machine[k] -= job[k]
                entry = dict(job=job["id"], machine=name, start=now, end=now + job["seconds"])
                active.append(entry)
                schedule.append(entry)
                break
            else:
                waiting.append((job, reasons))
        if now == 0:
            initial = {j["id"]: why for j, why in waiting}
        if not active:
            break
        # Release simultaneous completions together before ranking another wave.
        now = min(r["end"] for r in active)
        for row in active:
            if row["end"] == now:
                for k in RESOURCES:
                    machines[row["machine"]][k] += jobs[row["job"]][k]
        active = [r for r in active if r["end"] != now]
        pending = [j for j, _ in waiting]
    return {"schedule": schedule, "waiting_at_start": initial,
            "blocked": {j["id"]: why for j, why in waiting}}


def dispatch(data, handlers, *, workers=4):
    """Run only immediate assignments via explicitly registered Python callbacks."""
    require(type(workers) is int and 1 <= workers <= 32, "workers must be 1–32")
    batch = [(r["machine"], r["job"]) for r in plan(data)["schedule"] if r["start"] == 0]
    require(len(batch) <= workers, "increase worker limit or reduce free capacity")
    calls = {}
    for key in batch:
        handler = handlers.get(key)
        require(callable(handler), f"no approved handler for {key}")
        calls[key] = handler
    if not calls:
        return {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {key: pool.submit(fn) for key, fn in calls.items()}
        return {key: future.result() for key, future in futures.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", help="JSON file, or - for stdin")
    parser.add_argument("--json", action="store_true", help="print the complete plan as JSON")
    parser.add_argument("--explain", metavar="JOB", help="show a single decision")
    args = parser.parse_args()
    try:
        if args.snapshot == "-":
            raw = sys.stdin.buffer.read(1048577)
        else:
            with open(args.snapshot, "rb") as source:
                raw = source.read(1048577)
        require(len(raw) <= 1048576, "input exceeds 1 MiB")
        output = plan(json.loads(raw.decode("utf-8"), object_pairs_hook=unique))
        if args.explain is not None:
            job = args.explain
            require(job in output["blocked"] or any(r["job"] == job for r in output["schedule"]),
                    "unknown job")
            output["schedule"] = [r for r in output["schedule"] if r["job"] == job]
            for k in ("blocked", "waiting_at_start"):
                output[k] = {j: why for j, why in output[k].items() if j == job}
    except (OSError, ValueError, RecursionError) as error:
        parser.error(ascii(str(error)))
    if args.json:
        print(json.dumps(output, indent=2))
    else:
        for row in output["schedule"]:
            print("{start:>5}–{end:<5} s  {job} → {machine}".format(**row))
        for job, reasons in output["waiting_at_start"].items():
            label = "BLOCKED" if job in output["blocked"] else "WAIT"
            print(f"{label} at 0 s  {job}   " + " | ".join(f"{m}: {r}" for m, r in reasons.items()))
    return 1 if output["blocked"] else 0


if __name__ == "__main__":
    sys.exit(main())
