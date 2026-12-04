"""CrewAI integration for HydraDB - external memory storage."""

from importlib.metadata import PackageNotFoundError, version

from .client import HydraChunk, HydraDBClient, HydraDBError
from .storage import HydraDBStorage

__all__ = ["HydraDBClient", "HydraChunk", "HydraDBError", "HydraDBStorage"]

try:
    __version__ = version("crewai-hydradb")
except PackageNotFoundError:  # running from a source tree that is not installed
    __version__ = "0.0.0+unknown"
