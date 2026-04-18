"""
Config Loader — finds config.yaml whether running in Docker (/app) or locally.
All modules import from here instead of hardcoding paths.
"""
import os
import yaml
from pathlib import Path

def _find_config() -> Path:
    # 1. Explicit env override
    env_path = os.getenv("CONFIG_PATH")
    if env_path and Path(env_path).exists():
        return Path(env_path)

    # 2. Docker default
    docker_path = Path("/app/config.yaml")
    if docker_path.exists():
        return docker_path

    # 3. Walk up from this file's directory
    here = Path(__file__).resolve().parent
    for directory in [here, here.parent, here.parent.parent]:
        candidate = directory / "config.yaml"
        if candidate.exists():
            return candidate

    raise FileNotFoundError(
        "config.yaml not found. Set CONFIG_PATH env var or place config.yaml "
        "in project root."
    )

CONFIG_PATH = _find_config()

with open(CONFIG_PATH) as f:
    CFG: dict = yaml.safe_load(f)

def get() -> dict:
    return CFG
