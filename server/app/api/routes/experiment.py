import asyncio

from typing import Literal

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/experiment", tags=["Experiment"])

@router.post("/wait-idle")
async def wait_idle(
    request: Request,
    prefetch_measurement: Literal["start", "finish"] | None = None,
) -> dict:
    executor = request.app.state.prefetch_executor
    
    if executor is None:
        return {
            "status": "idle",
            "prefetch_enabled": False,
            "prefetch_config": None,
            "cache_policy": request.app.state.cache_policy,
        }
    
    try:
        await asyncio.wait_for(
            executor.wait_idle(),
            timeout=20.0,
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Prefetch executor did not become idle")
    
    result = {
        "status": "idle",
        "prefetch_enabled": True,
        "prefetch_config": request.app.state.prefetch_config,
        "cache_policy": request.app.state.cache_policy,
    }
    
    if prefetch_measurement == "start":
        await request.app.state.cache_controller.start_prefetch_measurement()
    elif prefetch_measurement == "finish":
        outcomes = await request.app.state.cache_controller.finish_prefetch_measurement()
        if outcomes is None:
            raise HTTPException(status_code=409, detail="Prefetch measurement not started")
        result["prefetch_outcomes"] = outcomes
    
    return result