"""Test data and helpers. All data is made up (fake person, test IBAN, Luhn-valid test IMEI)."""

from datetime import date

from harmony_mcp.config import Credentials
from harmony_mcp.models import ContractRequest

TODAY = date(2026, 12, 10)
GOOD_IMEI = "490154203237518"
TEST_IBAN = "NL91ABNA0417164300"
DEMO_LOGIN = Credentials("demo", "demo-password")


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def contract_dict(**changes) -> dict:
    """A valid CreateContract body: an iPhone 17 Pro at EUR 1,299 with damage + theft cover."""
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
    }
    for path, value in changes.items():  # customer__countryCode="DE" or externalReference="x"
        if "__" in path:
            section, key = path.split("__")
            body[section][key] = value
        else:
            body[path] = value
    return body


def contract_request(**changes) -> ContractRequest:
    return ContractRequest.model_validate(contract_dict(**changes))
