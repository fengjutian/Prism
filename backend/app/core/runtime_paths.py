"""Local SQLite defaults, relative to the existing launch directory."""

from pathlib import Path


def default_database_url() -> str:
    legacy = Path("agent_platform.db")
    if legacy.exists() or legacy.is_symlink():
        return "sqlite:///./agent_platform.db"
    directory = Path(".runtime/database")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return "sqlite:///./.runtime/database/agent_platform.db"
