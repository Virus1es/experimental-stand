import argparse
import csv
import json

from pathlib import Path
from statistics import mean

MODES = ("lru-frequency", "reuse-aware-lru-frequency")
SHIFT_PHASES = ("before_shift", "after_shift")
ORIGIN_FIELDS = (
    "origin_requests",
    "origin_bytes",
    "origin_demand_bytes",
    "origin_prefetch_bytes",
)

def aggregate(mode, section,runs):
    if section == "total":
        requests = sum(run["sent_requests"] for run in runs)
        hits = sum(run["metrics"]["hits"] for run in runs)
        mean_p95 = mean(run["latency_ms"]["p95"] for run in runs)
    else:
        windows = [run["popularity_shift"][section] for run in runs]
        requests = sum(window["requests"] for window in windows)
        hits = sum(window["hits"] for window in windows)
        p95_values = [window["p95_ms"] for window in windows if window["requests"] > 0]
        mean_p95 = mean(p95_values) if p95_values else None
    
    row = {
        "section": section,
        "mode": mode,
        "pairs": len(runs),
        "requests": requests,
        "hits": hits,
        "hit_rate_pct": 100 * hits / requests if requests else None,
        "mean_p95_ms": mean_p95,
    }
    
    if section == "total":
        for field in ORIGIN_FIELDS:
            row[field] = sum(run["metrics"][field] for run in runs)
        if all("prefetch_outcomes" in run for run in runs):
            outcomes = [run["prefetch_outcomes"] for run in runs]
            loaded = sum(item["loaded"] for item in outcomes)
            used = sum(item["used"] for item in outcomes)
            row["prefetch_loaded"] = loaded
            row["prefetch_used"] = used
            row["prefetch_pending_at_end"] = sum(item["pending_at_end"] for item in outcomes)
            row["prefetch_used_pct"] = 100 * used / loaded if loaded else None
    
    return row

def summarize(manifest):
    pairs = manifest["pairs"]
    if manifest["status"] != "completed" or not pairs or len(pairs) != manifest["requested_repeats"]:
        raise ValueError("Expected a complete series with all requested pairs")
    
    by_mode = {mode: [] for mode in MODES}
    for pair in pairs:
        index = pair["pair_index"]
        if pair["workload_validation"]["matched"] is not True:
            raise ValueError(f"Pair {index}: workload mismatch")
        
        runs = {run["mode"]: run["results"] for run in pair["runs"]}
        
        if set(runs) != set(MODES) or len(pair["runs"]) != len(MODES):
            raise ValueError(f"Pair {index}: unexpected cache policies")
        counts = {run["sent_requests"] for run in runs.values()}
        if len(counts) != 1 or min(counts) <= 0 or any(run["failure_count"] for run in runs.values()):
            raise ValueError(f"Pair {index}: request counts differ or contain failures")
        for mode, run in runs.items():
            by_mode[mode].append(run)
    
    runs = [run for mode in MODES for run in by_mode[mode]]
    sections = ("total",)
    if any("popularity_shift" in run for run in runs):
        if not all("popularity_shift" in run for run in runs):
            raise ValueError("Popularity-shift data is missing for one or more runs")
        sections += SHIFT_PHASES
    
    return [
        aggregate(mode, section, by_mode[mode])
        for section in sections
        for mode in MODES
    ]

def format_number(value, unit):
    return "n/a" if value is None else f"{value:.2f}{unit}"

def main():
    parser = argparse.ArgumentParser(description="Summarize a cache policy comparison")
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    
    manifest = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
    rows = summarize(manifest)
    output = args.manifest.with_name(f"{args.manifest.stem}_cache_policy_summary.csv")
    fieldnames = list(dict.fromkeys(key for row in rows for key in row))
    with output.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        
    print(f"{manifest['run_id']}: {len(manifest['pairs'])} matched pairs")
    for row in rows:
        print(
            f"{row['section']:12} {row['mode']:25} N={row['requests']:>5} "
            f"hit={format_number(row['hit_rate_pct'], '%')} "
            f"mean p95={format_number(row['mean_p95_ms'], ' ms')}"
        )
        if row["section"] == "total":
            print(
                f" Origin: {row['origin_requests']} requests, {row['origin_bytes']} bytes "
                f"(demand={row['origin_demand_bytes']}, prefetch={row['origin_prefetch_bytes']})"
            )
            if "prefetch_loaded" in row:
                print(
                    f" Prefetch used: {row['prefetch_used']}/{row['prefetch_loaded']} "
                    f"({format_number(row['prefetch_used_pct'], '%')})"
                )
    
    print(f"CSV: {output}")
    
if __name__ == "__main__":
    main()