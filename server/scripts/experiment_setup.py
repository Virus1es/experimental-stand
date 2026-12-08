import json
import subprocess
import sys

from pathlib import Path

from app.services.trace_service import TraceService
from scripts.experiment_metadata import DEFAULT_TRACE_PATH, file_sha256

SERVER_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = SERVER_DIR.parent

COMPOSE = [
    "docker",
    "compose",
    "-f",
    "compose.experiment.yml"
]

def ensure_experiment_services(trace_path: Path = DEFAULT_TRACE_PATH) -> None:
    """Подготавливает трассу и базовые сервисы эксперимента"""
    
    if not trace_path.is_file():
        if trace_path != DEFAULT_TRACE_PATH:
            raise RuntimeError(f"Trace CSV is missing: {trace_path}")
        
        print("Wrokload trace is missing. Generating...", flush=True)
        
        subprocess.run(
            [sys.executable, "-m", "scripts.generate_web_trace"],
            cwd=SERVER_DIR,
            check=True,
        )
    metadata_path = trace_path.with_suffix(".metadata.json")
    
    if not metadata_path.is_file():
        raise RuntimeError(
            f"Trace metadata is missing: {metadata_path}. "
            "Restore the metadata without overwriting the CSV."
        )
    
    metadata = json.loads(
        metadata_path.read_text(encoding="utf-8")
    )
    
    trace = TraceService.load_csv(trace_path)
    
    actual_metadata = TraceService.build_metadata(
        trace,
        source=metadata["source"],
        source_format=metadata["format"],
        parameters=metadata.get("parameters"),
    )
    
    if actual_metadata["sha256"] != metadata["sha256"]:
        raise RuntimeError(
            "Trace check sum mismatch. "
            "The CSV does not match its metadata."
        )
    
    print(f"Trace verified: {len(trace)} requests", flush=True)
    
    subprocess.run(
        [
            *COMPOSE,
            "up",
            "-d",
            "--wait",
            "redis",
            "origin",
        ],
        cwd=PROJECT_DIR,
        check=True,
    )

def verify_backend_trace(trace_path: Path = DEFAULT_TRACE_PATH) -> None:
    """Проверяет совпадение CSV на хосте и внутри Backend"""
    
    expected_sha256 = file_sha256(trace_path)
    
    command = (
        "from pathlib import Path; "
        "import hashlib, os; "
        "p = Path('/app') / os.environ['PREFETCH_TRAIN_TRACE']; "
        "print(hashlib.sha256(p.read_bytes()).hexdigest())"
    )
    
    process = subprocess.run(
        [
            *COMPOSE,
            "exec",
            "-T",
            "backend",
            "python",
            "-c",
            command,
        ],
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=True,
    )
    
    actual_sha256 = process.stdout.strip()
    
    if actual_sha256 != expected_sha256:
        raise RuntimeError(
            "Backend trace differs from the local trace. "
            f"Check PREFETCH_TRAIN_TRACE and the container files for {trace_path.name}"
        )
    
    print("Backend trace SHA256: MATCHED", flush=True)