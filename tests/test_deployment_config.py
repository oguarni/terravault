"""Guard the Compose wiring that no single file can check on its own.

A mismatch here starts cleanly and fails quietly: Prometheus gets a 400 for a
host the API does not trust, or every client behind Caddy shares one rate limit.
"""
import ipaddress
import json
import re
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
