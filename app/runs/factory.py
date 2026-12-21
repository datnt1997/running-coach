"""Which `RunSource` the app uses; tests override `get_run_source` through `app.dependency_overrides`."""
from app.runs.stored import get_run_source

__all__ = ["get_run_source"]
