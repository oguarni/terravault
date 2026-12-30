"""Guard the Compose wiring that no single file can check on its own.

A mismatch here starts cleanly and fails quietly: Prometheus gets a 400 for a
host the API does not trust, or every client behind Caddy shares one rate limit.
"""
import ipaddress
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str) -> dict:
    return yaml.safe_load((REPO_ROOT / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["docker-compose.yml", ".env.example", "docs/DEPLOY_GCP.md"])
def test_every_documented_host_list_accepts_the_prometheus_scrape(name):
    jobs = {job["job_name"]: job for job in _load("monitoring/prometheus.yml")["scrape_configs"]}
    target = jobs["terravault-api"]["static_configs"][0]["targets"][0]
    text = (REPO_ROOT / name).read_text(encoding="utf-8")

    host_lists = re.findall(r"TERRAVAULT_API_TRUSTED_HOSTS[^\[\n]*(\[[^\]]*\])", text)

    assert host_lists
    for hosts in host_lists:
        assert target.partition(":")[0] in json.loads(hosts)


def test_api_trusts_forwarded_addresses_from_caddy_only():
    compose = _load("docker-compose.yml")
    environment = dict(
        entry.split("=", 1) for entry in compose["services"]["terravault-api"]["environment"]
    )
    caddy = compose["services"]["caddy"]["networks"]["terravault-network"]["ipv4_address"]
    network = compose["networks"]["terravault-network"]["ipam"]["config"][0]

    assert environment["FORWARDED_ALLOW_IPS"] == caddy
    assert ipaddress.ip_address(caddy) in ipaddress.ip_network(network["subnet"])
    # A dynamic address inside the range could be handed to another container first.
    assert ipaddress.ip_address(caddy) not in ipaddress.ip_network(network["ip_range"])


@pytest.mark.parametrize("command", [
    ["scripts/generate_api_key.py", "--random"],
    ["scripts/generate_secrets.py", "--no-banner"],
])
def test_scripts_quote_the_hash_they_print_for_env(command):
    """Unquoted, Docker Compose expands the $ parts and the key stops working."""
    output = subprocess.run(
        [sys.executable, *command], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout

    assert re.search(r"^\s*TERRAVAULT_API_KEY_HASH='\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}'$", output, re.MULTILINE)
    assert not re.search(r"API_KEY_HASH=\$", output)


@pytest.mark.parametrize("name", [".env.example", "docs/DEPLOY_GCP.md"])
def test_documented_hash_line_is_quoted(name):
    text = (REPO_ROOT / name).read_text(encoding="utf-8")

    values = re.findall(r"^TERRAVAULT_API_KEY_HASH=(.*)$", text, re.MULTILINE)

    assert values
    assert all(value.startswith("'") and value.endswith("'") for value in values)
