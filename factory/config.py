"""Harness configuration, read from the environment once."""
from __future__ import annotations

import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent

# A local .env (never committed) sets anything not already in the environment.
if (ROOT / ".env").exists():
    for _line in (ROOT / ".env").read_text().splitlines():
        if "=" in _line and not _line.lstrip().startswith("#"):
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"'))
HARNESS_NAME = "delivery-harness"
HARNESS_VERSION = "0.3.0"

# Where records live. In the Sim Hours sandbox SIMHOURS_WORKDIR is set; locally the repo itself.
WORKDIR = pathlib.Path(os.environ.get("SIMHOURS_WORKDIR") or os.environ.get("HARNESS_WORKDIR") or ROOT)
RECORDS = pathlib.Path(os.environ.get("HARNESS_RECORDS") or ROOT)  # ledger/, conversations/, deliveries/
VAR = WORKDIR / "var"  # runtime state: sqlite, deployed versions, product repos
PRODUCTS = pathlib.Path(os.environ.get("HARNESS_PRODUCTS") or (WORKDIR / "products"))
# The holdout checks live outside every product repository and are never put in a builder prompt.
CHECKS = pathlib.Path(os.environ.get("HARNESS_CHECKS") or (ROOT / "checks"))
TEMPLATES = ROOT / "templates"

PORT = int(os.environ.get("PORT", "8443"))
PUBLIC_URL = os.environ.get("HARNESS_PUBLIC_URL", "").rstrip("/")  # https address of the front door (HTTPS transport)
FRONTDOOR_SECRET = os.environ.get("SIMHOURS_SIGNING_SECRET", "")  # whsec_... (HTTPS transport)

# Relay transport
RELAY_URL = os.environ.get("SIMHOURS_RELAY_URL", "")  # e.g. https://<sim hours host>/api/mcp/relay
RELAY_KEY = os.environ.get("SIMHOURS_RELAY_KEY", "")  # swrelay.v1....

# Version ports for the products' running versions
APP_PORT_BASE = int(os.environ.get("HARNESS_APP_PORT_BASE", "9100"))

# Models. Sandbox: SIMHOURS_MODEL_*; locally: any OpenAI-compatible endpoint.
MODEL_OPENAI_BASE_URL = os.environ.get("SIMHOURS_MODEL_OPENAI_BASE_URL") or os.environ.get("HARNESS_OPENAI_BASE_URL", "")
MODEL_ANTHROPIC_BASE_URL = os.environ.get("SIMHOURS_MODEL_ANTHROPIC_BASE_URL") or os.environ.get("HARNESS_ANTHROPIC_BASE_URL", "")
MODEL_API_KEY = os.environ.get("SIMHOURS_MODEL_API_KEY") or os.environ.get("HARNESS_MODEL_API_KEY", "")
BUDGET_USD = float(os.environ.get("SIMHOURS_BUDGET_USD") or os.environ.get("HARNESS_BUDGET_USD") or "5")
BUILDER_MODEL = os.environ.get("HARNESS_BUILDER_MODEL", "")
EXAMINER_MODEL = os.environ.get("HARNESS_EXAMINER_MODEL", "")
READER_MODEL = os.environ.get("HARNESS_READER_MODEL", "")

# Product repositories
GIT_REMOTE = os.environ.get("SIMHOURS_GIT_REMOTE", "")  # sandbox: push product repos here
GITHUB_TOKEN = os.environ.get("HARNESS_GITHUB_TOKEN", "")  # a GitHub App installation / bot token, never a personal one
GITHUB_OWNER = os.environ.get("HARNESS_GITHUB_OWNER", "")
BOT_NAME = os.environ.get("HARNESS_BOT_NAME", "delivery-harness[bot]")
BOT_EMAIL = os.environ.get("HARNESS_BOT_EMAIL", "delivery-harness@users.noreply.github.com")

KILL_SWITCH = VAR / "KILL"  # touch this file to stop all new work for every run

for d in (VAR, PRODUCTS, RECORDS / "ledger", RECORDS / "conversations", RECORDS / "deliveries", RECORDS / "runs"):
    d.mkdir(parents=True, exist_ok=True)
