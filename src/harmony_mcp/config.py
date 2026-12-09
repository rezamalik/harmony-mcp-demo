"""Settings from the environment, and credentials from the macOS Keychain.

HARMONY_TARGET chooses where the client talks to:
  * "standin" (default): the local stand-in (STANDIN, not Harmony), fake demo login.
  * "test": Harmony's test environment. Credentials come from the macOS Keychain.
  * "production" is refused in code. This demo never touches production.

Secrets are never read from files in the repo, and never printed or logged.
"""

import os
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import httpx

TEST_URL = "https://jubilee-ws.test.harmony.nl/"
PRODUCTION_HOST = "jubilee-ws.harmony.nl"  # named only so we can refuse it
DEFAULT_STANDIN_URL = "http://127.0.0.1:8000/"
KEYCHAIN_SERVICE = "harmony-jubilee-test"


class ConfigError(Exception):
    """The configuration is missing, unsafe or not allowed."""


@dataclass(frozen=True)
class Settings:
    target: str  # "standin" or "test"
    base_url: str
    ledger_path: Path
    timeout_seconds: float = 10.0


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str = field(repr=False)  # never shown in repr(), logs or tracebacks


def refuse_production(base_url: str) -> None:
    """Raise if a URL points at Harmony production. Called by config AND by the client."""
    if httpx.URL(base_url).host.lower() == PRODUCTION_HOST:
        raise ConfigError("Harmony production is blocked in this demo.")


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    target = env.get("HARMONY_TARGET", "standin").strip().lower()
    if target in ("production", "prod", "live"):
        raise ConfigError("HARMONY_TARGET=production is blocked. Use 'standin' or 'test'.")
    if target == "standin":
        base_url = env.get("HARMONY_STANDIN_URL", DEFAULT_STANDIN_URL)
    elif target == "test":
        base_url = TEST_URL  # fixed: an environment variable cannot redirect it
    else:
        raise ConfigError(f"Unknown HARMONY_TARGET {target!r}. Use 'standin' or 'test'.")
    refuse_production(base_url)

    default_ledger = Path.home() / ".harmony-mcp" / "ledger.db"
    ledger_path = Path(env.get("HARMONY_LEDGER_PATH", str(default_ledger)))
    return Settings(target=target, base_url=base_url, ledger_path=ledger_path)


# The command runner is a parameter so tests can fake the `security` tool.
Runner = Callable[..., subprocess.CompletedProcess]


def load_credentials(
    settings: Settings, env: Mapping[str, str] = os.environ, run: Runner = subprocess.run
) -> Credentials:
    if settings.target == "standin":
        # The stand-in's demo login is not a secret.
        return Credentials(
            env.get("STANDIN_USERNAME", "demo"), env.get("STANDIN_PASSWORD", "demo-password")
        )
    return read_keychain(KEYCHAIN_SERVICE, run)


def read_keychain(service: str, run: Runner = subprocess.run) -> Credentials:
    """Read username (account) and password of a generic Keychain item with `security`."""
    how_to_add = (
        f"Add it yourself in Terminal: security add-generic-password -s {service} "
        "-a <your-username> -w   (it then asks for the password)"
    )
    # 1. Find the item and read its account name (the username). No password yet.
    meta = run(["security", "find-generic-password", "-s", service], capture_output=True, text=True)
    if meta.returncode != 0:
        raise ConfigError(f"No Keychain item for service {service!r}. {how_to_add}")
    match = re.search(r'"acct"<blob>="([^"]*)"', meta.stdout)
    if not match or not match.group(1):
        raise ConfigError(f"Keychain item {service!r} has no account name. {how_to_add}")
    username = match.group(1)

    # 2. Read the password itself (-w prints only the password).
    secret = run(
        ["security", "find-generic-password", "-s", service, "-a", username, "-w"],
        capture_output=True,
        text=True,
    )
    if secret.returncode != 0 or not secret.stdout.strip():
        raise ConfigError(f"Could not read the password for {service!r}. {how_to_add}")
    return Credentials(username, secret.stdout.rstrip("\n"))
