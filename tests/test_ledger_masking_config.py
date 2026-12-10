"""Unit tests for the ledger, log masking and configuration."""

import logging
import subprocess

import pytest

from harmony_mcp import ledger as L
from harmony_mcp.client import JubileeClient
from harmony_mcp.config import (
    TEST_URL,
    ConfigError,
    Credentials,
    load_credentials,
    load_settings,
    read_keychain,
)
from harmony_mcp.ledger import DuplicateSubmission, Ledger
from harmony_mcp.masking import MaskingFilter, masked, masked_body, scrub

# --- Ledger ---------------------------------------------------------------------------------


def test_ledger_lifecycle(ledger):
    ledger.start("ref-1", "standin", "SJ-PHONE-B3-DT")
    assert ledger.get("ref-1")["state"] == L.SUBMITTING
    ledger.mark_created("ref-1", "TEST-000101")
    assert ledger.by_contract_no("TEST-000101")["external_reference"] == "ref-1"
    ledger.mark_cancelled("TEST-000101")
    assert ledger.get("ref-1")["state"] == L.CANCELLED


def test_ledger_refuses_a_reference_twice(ledger):
    ledger.start("ref-1", "standin", "SJ-PHONE-B3-DT")
    ledger.mark_failed("ref-1", "refused")
    with pytest.raises(DuplicateSubmission):
        ledger.start("ref-1", "standin", "SJ-PHONE-B3-DT")


def test_ledger_lists_unresolved_attempts(ledger):
    ledger.start("ref-1", "standin", "A")
    ledger.start("ref-2", "standin", "B")
    ledger.mark_outcome_unknown("ref-2", "ReadTimeout")
    ledger.start("ref-3", "standin", "C")
    ledger.mark_created("ref-3", "TEST-000103")
    assert [r["external_reference"] for r in ledger.unresolved()] == ["ref-1", "ref-2"]


def test_ledger_survives_a_restart(tmp_path):
    path = tmp_path / "sub" / "ledger.db"
    first = Ledger(path)
    first.start("ref-1", "standin", "A")
    first.close()
    assert Ledger(path).get("ref-1")["state"] == L.SUBMITTING


# --- Masking --------------------------------------------------------------------------------


def test_resolve_closes_an_unresolved_attempt(ledger):
    ledger.start("r1", "standin", "T")
    ledger.mark_outcome_unknown("r1", "ReadTimeout")
    ledger.start("r2", "standin", "T")
    with pytest.raises(ValueError):
        ledger.resolve("r1", L.CREATED)  # created needs the contract number
    ledger.resolve("r1", L.CREATED, "TEST-000777")
    ledger.resolve("r2", L.FAILED)
    assert ledger.get("r1")["contract_no"] == "TEST-000777"
    assert ledger.get("r2")["state"] == L.FAILED
    assert ledger.unresolved() == []
    with pytest.raises(ValueError):
        ledger.resolve("r1", L.FAILED)  # already resolved


def test_ledger_command_lists_and_resolves(tmp_path, capsys):
    path = tmp_path / "ledger.db"
    ledger = Ledger(path)
    ledger.start("ref-x", "standin", "T")
    ledger.mark_outcome_unknown("ref-x", "ReadTimeout")
    ledger.close()
    L.main(["--path", str(path), "list"])
    assert "ref-x  outcome_unknown  standin" in capsys.readouterr().out
    L.main(["--path", str(path), "resolve", "ref-x", "failed"])
    L.main(["--path", str(path), "list"])
    assert "0 unresolved" in capsys.readouterr().out


def test_masked_hides_the_four_sensitive_fields():
    data = {
        "customer": {
            "ibanCode": "NL91ABNA0417164300",
            "emailAddress": "testa@example.com",
            "phoneNumber": "+31612345678",
            "dateOfBirth": "1990-05-15",
            "lastName": "Voorbeeld",
        }
    }
    out = masked(data)["customer"]
    assert out == {
        "ibanCode": "NL91**********4300",
        "emailAddress": "t***@example.com",
        "phoneNumber": "+31*******78",
        "dateOfBirth": "****-**-**",
        "lastName": "Voorbeeld",
    }
    assert data["customer"]["ibanCode"] == "NL91ABNA0417164300"  # the original is untouched


def test_plain_string_bodies_are_masked_by_endpoint():
    assert masked_body("/api/data/ValidateIban", "NL91ABNA0417164300") == "NL91**********4300"
    assert masked_body("/api/data/ValidateEmailAddress", "testa@example.com") == "t***@example.com"


def test_scrub_is_a_safety_net_for_free_text():
    text = scrub("iban NL91 ABNA 0417 1643 00, mail testa@example.com, tel +31 6 12345678")
    assert "0417" not in text and "testa@" not in text and "12345678" not in text


def test_masking_filter_on_a_log_record():
    record = logging.LogRecord(
        "x", logging.INFO, __file__, 1, "IBAN %s", ("NL91ABNA0417164300",), None
    )
    MaskingFilter().filter(record)
    assert record.getMessage() == "IBAN NL91**********4300"


# --- Config ---------------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["production", "PROD", "live"])
def test_production_target_is_refused(target):
    with pytest.raises(ConfigError, match="blocked"):
        load_settings({"HARMONY_TARGET": target})


def test_production_url_is_refused_even_through_the_standin_setting():
    with pytest.raises(ConfigError, match="blocked"):
        load_settings({"HARMONY_STANDIN_URL": "https://jubilee-ws.harmony.nl/"})


def test_client_refuses_production_url(ledger):
    with pytest.raises(ConfigError):
        JubileeClient("https://jubilee-ws.harmony.nl", Credentials("u", "p"), ledger)


def test_default_target_is_standin_and_test_url_is_fixed(tmp_path):
    assert load_settings({}).target == "standin"
    settings = load_settings({"HARMONY_TARGET": "test", "HARMONY_STANDIN_URL": "http://evil"})
    assert settings.base_url == TEST_URL


def test_unknown_target_is_refused():
    with pytest.raises(ConfigError):
        load_settings({"HARMONY_TARGET": "staging"})


def test_password_is_not_in_repr():
    assert "s3cret" not in repr(Credentials("api-user", "s3cret"))


class FakeSecurity:
    """Plays the macOS `security` command."""

    def __init__(self, has_item: bool = True):
        self.has_item = has_item
        self.calls: list[list[str]] = []

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if not self.has_item:
            return subprocess.CompletedProcess(args, 44, "", "item not found")
        if "-w" in args:
            return subprocess.CompletedProcess(args, 0, "s3cret\n", "")
        attrs = (
            'keychain: "login"\nattributes:\n    "acct"<blob>="api-user"\n    "svce"<blob>="x"\n'
        )
        return subprocess.CompletedProcess(args, 0, attrs, "")


def test_keychain_read():
    fake = FakeSecurity()
    creds = read_keychain("harmony-jubilee-test", run=fake)
    assert creds == Credentials("api-user", "s3cret")
    assert fake.calls[1][-3:] == ["-a", "api-user", "-w"]


def test_missing_keychain_item_explains_how_to_add_it():
    with pytest.raises(ConfigError, match="security add-generic-password -s harmony-jubilee-test"):
        read_keychain("harmony-jubilee-test", run=FakeSecurity(has_item=False))


def test_standin_credentials_do_not_touch_the_keychain():
    fake = FakeSecurity()
    creds = load_credentials(load_settings({}), env={}, run=fake)
    assert creds.username == "demo" and fake.calls == []


HOSTED = "https://harmony-demo-abc123.westeurope.cloudapp.azure.com/"


def test_hosted_standin_reads_its_login_from_the_keychain():
    fake = FakeSecurity()
    settings = load_settings({"HARMONY_STANDIN_URL": HOSTED})
    creds = load_credentials(settings, env={}, run=fake)
    assert creds == Credentials("api-user", "s3cret")
    assert fake.calls[0][-2:] == ["-s", "harmony-standin-hosted"]


def test_hosted_standin_ignores_the_local_demo_login():
    env = {"STANDIN_USERNAME": "demo", "STANDIN_PASSWORD": "demo-password"}
    creds = load_credentials(
        load_settings({"HARMONY_STANDIN_URL": HOSTED}), env=env, run=FakeSecurity()
    )
    assert creds.username == "api-user"


def test_hosted_standin_must_use_https():
    with pytest.raises(ConfigError, match="https"):
        load_settings({"HARMONY_STANDIN_URL": HOSTED.replace("https", "http")})


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/", "http://localhost:8000/"])
def test_local_standin_may_use_http(url):
    assert load_settings({"HARMONY_STANDIN_URL": url}).base_url == url
