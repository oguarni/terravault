"""Settings that decide whether the API is safe to start."""
import pytest
from pydantic import ValidationError

from terravault.config.settings import Settings


pytestmark = pytest.mark.unit


def build_settings(**values):
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize(
    "values, message",
    [
        pytest.param({"api_key_hash": "Change-Me"}, "placeholder", id="placeholder_hash"),
        pytest.param({"api_key_hash": "$2b$12$truncated"}, "too short", id="truncated_hash"),
        pytest.param({"rule_weight": 0.9, "ml_weight": 0.4}, "sum to 1.0", id="weights_over_one"),
        # A mistyped name would otherwise count as "not production" and publish the docs.
        pytest.param({"environment": "prod"}, "environment must be one of", id="unknown_environment"),
    ],
)
def test_unsafe_settings_are_rejected(values, message):
    with pytest.raises(ValidationError, match=message):
        build_settings(**values)


@pytest.mark.parametrize(
    "environment, enable_docs, expected",
    [
        ("development", None, True),
        ("production", None, False),
        ("PRODUCTION", None, False),
        ("production", True, True),
        ("development", False, False),
    ],
)
def test_production_hides_the_api_docs_unless_enabled(environment, enable_docs, expected):
    assert build_settings(environment=environment, enable_docs=enable_docs).docs_enabled is expected
