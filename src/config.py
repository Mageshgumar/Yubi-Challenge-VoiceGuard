import os
from pathlib import Path


def load_local_env():
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if not env_file.is_file():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        value = line.strip()
        if not value or value.startswith("#") or "=" not in value:
            continue
        key, raw_value = value.split("=", 1)
        key = key.strip()
        raw_value = raw_value.strip().strip("\"'")
        if key and key not in os.environ:
            os.environ[key] = raw_value


load_local_env()
