"""Tests for the stand-in itself: endpoints, business rules and the deliberate quirks.

All data is made up: a fake person, a made-up address, a test IBAN and Luhn-valid
test IMEIs.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from standin.app import Settings, create_app, iban_ok, imei_ok, luhn_ok

TODAY = date(2026, 12, 10)
GOOD_IMEI = "490154203237518"  # Luhn-valid test IMEI
TEST_IBAN = "NL91ABNA0417164300"  # well-known test IBAN


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def api(clock: FakeClock) -> TestClient:
    """A fresh stand-in with a logged-in client."""
    app = create_app(Settings(token_ttl_seconds=600), clock=clock, today=lambda: TODAY)
    client = TestClient(app)
    token = client.post(
        "/api/token/login/", json={"username": "demo", "password": "demo-password"}
    ).json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return client


def contract(**changes) -> dict:
    """A valid CreateContract body for an iPhone 17 Pro at EUR 1,299 (band 3)."""
    body = {
        "customer": {
            "gender": "Unknown",
            "initials": "T.",
            "firstname": "Testa",
            "middleName": "van",
            "lastName": "Voorbeeld",
            "dateOfBirth": "1990-05-15",
            "addressLine1": "Voorbeeldstraat",
            "addressLine2": "1",
            "zipCode": "1234AB",
            "city": "Teststad",
            "countryCode": "NL",
            "phoneNumber": "+31612345678",
            "emailAddress": "testa@example.com",
            "ibanCode": TEST_IBAN,
        },
        "insurance": {
            "startDate": TODAY.isoformat(),
            "templateCode": "SJ-PHONE-B3-DT",
            "discountCode": None,
            "acceptAutomaticPaymentCollection": True,
            "acceptPolicyTerms": True,
            "acceptPrivacyPolicy": True,
        },
        "device": {
            "itemNo": "PHONE-APPLE",
            "itemCategoryCode": "PHONE",
            "objectConditionCode": "NIEUW",
            "manufacturer": "Apple",
            "model": "iPhone 17 Pro",
            "imeiNo": GOOD_IMEI,
            "retailPrice": "1299.00",
            "purchaseDate": TODAY.isoformat(),
        },
        "externalReference": "demo-ref-1",
    }
    for path, value in changes.items():  # e.g. customer__countryCode="DE"
        section, key = path.split("__")
        body[section][key] = value
    return body


# --- Login and tokens ------------------------------------------------------------------


def test_every_response_is_marked_as_stand_in(api):
    assert api.post("/api/insurance/SearchItemCategory").headers["X-Stand-In"] == "true"


def test_landing_page_needs_no_login():
    response = TestClient(create_app(Settings())).get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    page = response.text
    assert "<title>Jubilee API stand-in (demo, not Harmony)</title>" in page
    for link in (
        'href="/docs"',
        'href="/health"',
        'href="https://github.com/rezamalik/harmony-mcp-demo"',
    ):
        assert link in page
    assert "Built by Reza Malik" in page


def test_health_needs_no_login():
    response = TestClient(create_app(Settings())).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "standIn": True}
    assert response.headers["X-Stand-In"] == "true"


def test_login_with_wrong_password_gives_array_error(api):
    r = api.post("/api/token/login/", json={"username": "demo", "password": "nope"})
    assert r.status_code == 401
    assert r.json() == ["Invalid username or password"]


def test_calls_without_token_get_plain_text_error(api):
    del api.headers["Authorization"]
    r = api.post("/api/insurance/SearchItemCategory", json={})
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("text/plain")


def test_token_expires_after_ten_minutes(api, clock):
    assert api.post("/api/insurance/SearchItemCategory").status_code == 200
    clock.now += 600
    r = api.post("/api/insurance/SearchItemCategory")
    assert r.status_code == 401
    assert "expired" in r.text


# --- Search ------------------------------------------------------------------------------


def test_categories_and_conditions(api):
    codes = [c["code"] for c in api.post("/api/insurance/SearchItemCategory", json={}).json()]
    assert "PHONE" in codes
    conditions = api.post("/api/insurance/SearchObjectConditions").json()
    assert {c["code"] for c in conditions} == {
        "GEBRUIKT",
        "GEREPAREERD",
        "NIEUW",
        "OMRUILING",
        "REFURBISHED",
    }


def test_search_manufacturer_and_item(api):
    makers = api.post(
        "/api/insurance/SearchManufacturer",
        json={"itemCategoryCode": "PHONE", "searchTerm": "", "exactMatch": False},
    ).json()
    assert {m["code"] for m in makers} == {"APPLE", "SAMSUNG", "GOOGLE"}

    items = api.post(
        "/api/insurance/SearchItem",
        json={"itemCategoryCode": "PHONE", "manufacturerCode": "APPLE", "searchTerm": "17 pro"},
    ).json()
    assert [i["model"] for i in items] == ["iPhone 17 Pro"]
    assert items[0]["itemNo"] == "PHONE-APPLE"


def test_templates_envelope_with_item_no(api):
    r = api.post(
        "/api/insurance/SearchTemplates", json={"itemNo": "PHONE-APPLE", "retailPrice": 1299}
    )
    plans = r.json()["templates"]
    assert [p["title"] for p in plans] == ["Schade", "Schade + Diefstal"]
    assert plans[1]["code"] == "SJ-PHONE-B3-DT"
    assert plans[1]["insuredComponents"]["theft"] is True


def test_templates_bare_array_with_manufacturer_and_category(api):
    r = api.post(
        "/api/insurance/SearchTemplates",
        json={"itemCategoryCode": "PHONE", "manufacturerCode": "APPLE", "retailPrice": 1299.0},
    )
    assert isinstance(r.json(), list)
    assert len(r.json()) == 2


def test_templates_retail_price_must_be_a_number_of_at_least_1(api):
    as_string = api.post(
        "/api/insurance/SearchTemplates", json={"itemNo": "PHONE-APPLE", "retailPrice": "1299"}
    )
    assert as_string.status_code == 400
    assert "retailPrice" in as_string.json()["errors"]
    too_low = api.post(
        "/api/insurance/SearchTemplates", json={"itemNo": "PHONE-APPLE", "retailPrice": 0.5}
    )
    assert too_low.status_code == 400


def test_templates_model_longer_than_20_characters_is_refused(api):
    r = api.post(
        "/api/insurance/SearchTemplates",
        json={"itemNo": "WEARABLES-APPLE", "model": "Apple Watch Series 11", "retailPrice": 449},
    )
    assert r.status_code == 400


def test_templates_unknown_item_and_terms(api):
    unknown = api.post(
        "/api/insurance/SearchTemplates", json={"itemNo": "PHONE-NOKIA", "retailPrice": 99}
    )
    assert unknown.status_code == 400
    assert unknown.json()["code"] == "UNKNOWN_ITEM"
    with_terms = api.post(
        "/api/insurance/SearchTemplates",
        json={"itemNo": "PHONE-APPLE", "retailPrice": 99, "includeTermsOfConditions": True},
    ).json()["templates"]
    assert all("termsOfConditions" in t for t in with_terms)


def test_no_cover_above_the_highest_price_band(api):
    r = api.post(
        "/api/insurance/SearchTemplates", json={"itemNo": "PHONE-APPLE", "retailPrice": 9999}
    )
    assert r.json() == {"templates": []}


def test_search_address(api):
    found = api.post("/api/data/SearchAddress", json={"zipCode": "1234 ab", "houseNo": "1"}).json()
    assert found[0]["street"] == "Voorbeeldstraat"
    assert (
        api.post("/api/data/SearchAddress", json={"zipCode": "1234AB", "houseNo": "999"}).json()
        == []
    )
    # houseNo must be a string, as the spec says
    assert (
        api.post("/api/data/SearchAddress", json={"zipCode": "1234AB", "houseNo": 1}).status_code
        == 400
    )


# --- Validation ---------------------------------------------------------------------------


def test_validation_shapes_differ_per_endpoint(api):
    assert api.post("/api/data/ValidateImei", json=GOOD_IMEI).json() is True
    assert api.post("/api/data/ValidateIban", json=TEST_IBAN).json() == {"isValid": True}
    assert api.post("/api/data/ValidatePhoneNumber", json="+31612345678").json() == {
        "success": True
    }
    assert api.post("/api/data/ValidateEmailAddress", json="testa@example.com").json() is True
    serial = api.post(
        "/api/data/ValidateSerialNo", json={"manufacturer": "Lenovo", "serialNo": "PF4ABC1234"}
    )
    assert serial.json() == {"success": True}


def test_validation_rejects_bad_values(api):
    assert (
        api.post("/api/data/ValidateImei", json="353456789012345").json() is False
    )  # spec example fails Luhn
    assert api.post("/api/data/ValidateIban", json="NL70ABNA00000000").json() == {"isValid": False}
    assert api.post("/api/data/ValidatePhoneNumber", json="12345").json() == {"success": False}
    assert api.post("/api/data/ValidateEmailAddress", json="not-an-email").json() is False


def test_validation_body_must_be_a_plain_string(api):
    r = api.post("/api/data/ValidateImei", json={"value": GOOD_IMEI})
    assert r.status_code == 400


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("490154203237518", True),
        ("356938035643809", True),
        ("490154203237519", False),
        ("12345", False),
    ],
)
def test_imei_check(value, ok):
    assert imei_ok(value) is ok


def test_luhn_and_iban_helpers():
    assert luhn_ok("79927398713")
    assert iban_ok("NL91 ABNA 0417 1643 00")
    assert iban_ok("BE68539007547034")
    assert not iban_ok("NL91ABNA041716430")  # one digit short


# --- CreateContract and CancelContract -----------------------------------------------------


def test_create_and_cancel_contract(api):
    r = api.post("/api/insurance/CreateContract", json=contract())
    assert r.status_code == 200, r.text
    contract_no = r.json()["contractNo"]
    assert contract_no.startswith("TEST-")
    assert r.json()["status"] == "created"

    cancel = api.post("/api/insurance/CancelContract", json={"contractNo": contract_no})
    assert cancel.json() == {"contractNo": contract_no, "status": "cancelled"}
    again = api.post("/api/insurance/CancelContract", json={"contractNo": contract_no})
    assert again.status_code == 409
    assert again.headers["content-type"].startswith("text/plain")


def test_cancel_unknown_contract(api):
    r = api.post("/api/insurance/CancelContract", json={"contractNo": "TEST-999999"})
    assert r.status_code == 404
    assert "not found" in r.json()["message"]


def test_contract_numbers_are_unique(api):
    first = api.post("/api/insurance/CreateContract", json=contract()).json()["contractNo"]
    second = api.post("/api/insurance/CreateContract", json=contract()).json()["contractNo"]
    assert first != second


@pytest.mark.parametrize(
    ("changes", "bad_property"),
    [
        (
            {"customer__dateOfBirth": (TODAY - timedelta(days=17 * 365)).isoformat()},
            "customer.dateOfBirth",
        ),
        ({"customer__countryCode": "DE"}, "customer.countryCode"),
        ({"customer__initials": ""}, "customer.initials"),
        ({"customer__gender": "X"}, "customer.gender"),
        ({"customer__ibanCode": "NL00ABNA0000000000"}, "customer.ibanCode"),
        ({"customer__emailAddress": "nope"}, "customer.emailAddress"),
        ({"customer__phoneNumber": "123"}, "customer.phoneNumber"),
        ({"insurance__startDate": (TODAY - timedelta(days=15)).isoformat()}, "insurance.startDate"),
        ({"insurance__startDate": (TODAY + timedelta(days=1)).isoformat()}, "insurance.startDate"),
        ({"insurance__acceptPolicyTerms": False}, "insurance.acceptPolicyTerms"),
        ({"insurance__templateCode": "SJ0001"}, "insurance.templateCode"),
        ({"insurance__templateCode": "SJ-PHONE-B1-D"}, "insurance.templateCode"),  # wrong band
        ({"device__purchaseDate": (TODAY + timedelta(days=1)).isoformat()}, "device.purchaseDate"),
        ({"device__imeiNo": "353456789012345"}, "device.imeiNo"),
        ({"device__imeiNo": None}, "device.imeiNo"),
        ({"device__objectConditionCode": "NEW"}, "device.objectConditionCode"),
        ({"device__retailPrice": "1.299,00"}, "device.retailPrice"),
        ({"device__itemNo": "PHONE-NOKIA"}, "device.itemNo"),
    ],
)
def test_create_contract_enforces_business_rules(api, changes, bad_property):
    r = api.post("/api/insurance/CreateContract", json=contract(**changes))
    assert r.status_code == 400
    assert bad_property in [p["property"] for p in r.json()]


def test_belgian_customer_does_not_need_initials(api):
    body = contract(
        customer__countryCode="BE",
        customer__initials="",
        customer__phoneNumber="+32470123456",
        customer__ibanCode="BE68539007547034",
    )
    assert api.post("/api/insurance/CreateContract", json=body).status_code == 200


def test_start_date_14_days_back_is_allowed(api):
    body = contract(insurance__startDate=(TODAY - timedelta(days=14)).isoformat())
    assert api.post("/api/insurance/CreateContract", json=body).status_code == 200


def test_customer_turning_18_today_is_allowed(api):
    body = contract(customer__dateOfBirth=TODAY.replace(year=TODAY.year - 18).isoformat())
    assert api.post("/api/insurance/CreateContract", json=body).status_code == 200


def test_non_phone_needs_serial_number(api):
    laptop = contract(
        device__itemNo="NOTEBOOK-LENOVO",
        device__itemCategoryCode="NOTEBOOK",
        device__manufacturer="Lenovo",
        device__model="ThinkPad X1 Carbon",
        device__imeiNo=None,
        device__retailPrice="1899.00",
        insurance__templateCode="SJ-NOTEBOOK-B4-D",
    )
    r = api.post("/api/insurance/CreateContract", json=laptop)
    assert "device.serialNo" in [p["property"] for p in r.json()]
    laptop["device"]["serialNo"] = "PF4ABC1234"
    assert api.post("/api/insurance/CreateContract", json=laptop).status_code == 200


def test_device_retail_price_as_number_is_refused(api):
    r = api.post("/api/insurance/CreateContract", json=contract(device__retailPrice=1299.0))
    assert r.status_code == 400
    assert "device.retailPrice" in r.json()["errors"]


def test_all_problems_are_reported_at_once(api):
    body = contract(customer__countryCode="DE", insurance__acceptPrivacyPolicy=False)
    props = [p["property"] for p in api.post("/api/insurance/CreateContract", json=body).json()]
    assert {"customer.countryCode", "insurance.acceptPrivacyPolicy"} <= set(props)
