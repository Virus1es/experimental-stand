from collections import Counter
from dataclasses import replace
from pathlib import Path

from app.services.trace_service import TraceService

SOURCE = Path("data/traces/web_workload.csv")
OUTPUT = SOURCE.with_name("web_workload_popularity_shift.csv")
CATALOG_REQUESTS = 8_000
SHIFT_AFTER_REQUESTS = 8_700

PRODUCT_SWAPS = (
    ("/api/products/1", ("/api/products/11")),
    ("/api/products/2", ("/api/products/59")),
    ("/api/products/3", ("/api/products/69")),
)

def main() -> None:
    trace = TraceService.load_csv(SOURCE)
    if len(trace) <= SHIFT_AFTER_REQUESTS:
        raise ValueError("Trace ends before the popularity shifts")
    
    swaps = dict(PRODUCT_SWAPS)
    swaps.update({second: first for first, second in PRODUCT_SWAPS})
    sizes = {
        access.resource_id: access.size_bytes
        for access in trace[:CATALOG_REQUESTS]
    }
    
    if not swaps.keys() <= sizes.keys():
        raise ValueError("Swap resources must belong to the training catalog")
    
    shifted = trace[:SHIFT_AFTER_REQUESTS]
    for access in trace[SHIFT_AFTER_REQUESTS:]:
        replacement = swaps.get(access.resource_id)
        if replacement is None:
            shifted.append(access)
        else:
            shifted.append(replace(
                access,
                resource_id=replacement,
                size_bytes=sizes[replacement]
            ))
    
    TraceService.save_csv(shifted, OUTPUT)
    TraceService.save_metadata(
        shifted,
        OUTPUT.with_suffix(".metadata.json"),
        source="synthentic_web_workload_popularity_shift",
        source_format="csv",
        parameters={
            "base_trace": SOURCE.name,
            "shift_after_requests": SHIFT_AFTER_REQUESTS,
            "product_swaps": PRODUCT_SWAPS,
        },
    )
    
    before = shifted[CATALOG_REQUESTS:SHIFT_AFTER_REQUESTS]
    after = shifted[SHIFT_AFTER_REQUESTS:]
    for label, phase in (("Before shift", before), ("After shift", after)):
        counts = Counter(
            access.resource_id for access in phase
            if access.resource_id.startswith("/api/products/")
        )
        print(label, counts.most_common(3))
    
    print(f"Saved {len(shifted)} requests to {OUTPUT}")
    
if __name__ == "__main__":
    main()