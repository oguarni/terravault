"""What the scanner needs from the infrastructure layer."""
from typing import Any, Dict, Protocol, Tuple

import numpy as np


class TerraformParser(Protocol):
    """Reads a Terraform file."""

    def parse(self, filepath: str) -> Tuple[Dict[str, Any], str]:
        """Return the parsed tree and the raw text."""


class RiskPredictor(Protocol):
    """Scores how unusual a feature vector is."""

    def predict_risk(self, features: np.ndarray) -> Tuple[float, str]:
        """Return the risk from 0 to 100 and the confidence."""
