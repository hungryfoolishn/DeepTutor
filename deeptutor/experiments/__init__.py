"""Cognitive Experiment Lab — experiment domain (S0.1).

Formal contracts, trusted deterministic engines, the SQLite fact store,
the NL adapter and the application service. Wired through the module
manifest ``cognitive-lab.json``.
"""

from deeptutor.experiments.models import ExperimentSpec
from deeptutor.experiments.service import (
    ExperimentError,
    ExperimentService,
    get_experiment_service,
)

__all__ = [
    "ExperimentSpec",
    "ExperimentError",
    "ExperimentService",
    "get_experiment_service",
]
