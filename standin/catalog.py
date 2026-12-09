"""Fake reference data for the stand-in: categories, manufacturers, devices and plans.

Everything here is made up for the demo. Premiums and excess fees are clearly fake
numbers; they are NOT Harmony's prices.
"""

from dataclasses import dataclass

# Category codes follow the spec's default list. A real account may have a different set.
CATEGORIES = [
    {"code": "PHONE", "description": "Mobile phones"},
    {"code": "TABLET", "description": "Tablets"},
    {"code": "NOTEBOOK", "description": "Laptops / Notebooks"},
    {"code": "WEARABLES", "description": "Wearable devices"},
    {"code": "OTHER", "description": "Other device types"},
]

# Conditions are Dutch codes and must be used verbatim (spec section 4.4).
OBJECT_CONDITIONS = [
    {"code": "GEBRUIKT", "description": "Used"},
    {"code": "GEREPAREERD", "description": "Repaired"},
    {"code": "NIEUW", "description": "New"},
    {"code": "OMRUILING", "description": "Replacement / exchange"},
    {"code": "REFURBISHED", "description": "Refurbished"},
]

MANUFACTURERS = {
    "APPLE": "Apple",
    "SAMSUNG": "Samsung",
    "GOOGLE": "Google",
    "LENOVO": "Lenovo",
    "GARMIN": "Garmin",
}


@dataclass(frozen=True)
class Device:
    category: str
    manufacturer_code: str
    model: str
    list_price: float

    @property
    def item_no(self) -> str:
        # The spec says itemNo is "<CATEGORY>-<MANUFACTURER>", e.g. PHONE-APPLE.
        # So several models share one itemNo; the model is sent separately.
        return f"{self.category}-{self.manufacturer_code}"

    def as_json(self) -> dict:
        return {
            "itemNo": self.item_no,
            "itemCategoryCode": self.category,
            "manufacturerCode": self.manufacturer_code,
            "manufacturer": MANUFACTURERS[self.manufacturer_code],
            "model": self.model,
            "retailPrice": self.list_price,
        }


DEVICES = [
    Device("PHONE", "APPLE", "iPhone 17 Pro", 1299.00),
    Device("PHONE", "APPLE", "iPhone 17", 969.00),
    Device("PHONE", "SAMSUNG", "Galaxy S26", 999.00),
    Device("PHONE", "GOOGLE", "Pixel 10", 899.00),
    Device("TABLET", "SAMSUNG", "Galaxy Tab S10", 849.00),
    Device("NOTEBOOK", "LENOVO", "ThinkPad X1 Carbon", 1899.00),
    Device("WEARABLES", "APPLE", "Watch Series 11", 449.00),
    Device("WEARABLES", "GARMIN", "Forerunner 970", 749.00),
]

# All itemNo values that exist, e.g. {"PHONE-APPLE", "TABLET-SAMSUNG", ...}.
ITEM_NOS = {d.item_no for d in DEVICES}


# --- Plans ---------------------------------------------------------------------------
# Price bands: (band number, highest retail price in the band). Above the last band
# the stand-in offers no cover.
PRICE_BANDS = [(1, 500.0), (2, 1000.0), (3, 1500.0), (4, 2500.0)]

# Fake monthly premiums (EUR) per band for the damage-only plan, and the extra for theft.
DAMAGE_PREMIUM = {1: 4.99, 2: 7.99, 3: 10.99, 4: 14.99}
THEFT_EXTRA = {1: 2.00, 2: 3.00, 3: 4.00, 4: 5.00}
# Fake excess fees (EUR) per band.
EXCESS_DAMAGE = {1: 49.0, 2: 79.0, 3: 99.0, 4: 149.0}
EXCESS_THEFT = {1: 99.0, 2: 129.0, 3: 149.0, 4: 199.0}

PLAN_DAMAGE = "D"
PLAN_DAMAGE_THEFT = "DT"


def price_band(retail_price: float) -> int | None:
    """Return the band number for a price, or None when there is no cover."""
    for band, upper in PRICE_BANDS:
        if retail_price <= upper:
            return band
    return None


def template_code(category: str, band: int, plan: str) -> str:
    """Build a template code like 'SJ-PHONE-B3-DT' (max 20 characters, as the spec says)."""
    return f"SJ-{category}-B{band}-{plan}"


def parse_template_code(code: str) -> tuple[str, int, str] | None:
    """Split a template code into (category, band, plan), or None if it is not ours."""
    parts = code.split("-")
    if len(parts) != 4 or parts[0] != "SJ" or not parts[2].startswith("B"):
        return None
    category, band_text, plan = parts[1], parts[2][1:], parts[3]
    if not band_text.isdigit() or plan not in (PLAN_DAMAGE, PLAN_DAMAGE_THEFT):
        return None
    band = int(band_text)
    if band not in DAMAGE_PREMIUM or category not in {c["code"] for c in CATEGORIES}:
        return None
    return category, band, plan


def templates_for(category: str, retail_price: float) -> list[dict]:
    """The two plans for a device category and price: 'Schade' and 'Schade + Diefstal'."""
    band = price_band(retail_price)
    if band is None:
        return []
    damage = {
        "code": template_code(category, band, PLAN_DAMAGE),
        "name": f"{category} Schade B{band}",
        "title": "Schade",
        "packageName": "Schade",
        "planName": "Maandelijks",
        "invoicePeriodAmount": DAMAGE_PREMIUM[band],
        "invoicePeriodLength": 1,  # billed every 1 month
        "excessFeeDamage": EXCESS_DAMAGE[band],
        "excessFeeTheft": 0.0,  # theft is not covered by this plan
        "insuredComponents": {"damage": True, "liquidDamage": True, "theft": False},
    }
    theft = {
        "code": template_code(category, band, PLAN_DAMAGE_THEFT),
        "name": f"{category} Schade + Diefstal B{band}",
        "title": "Schade + Diefstal",
        "packageName": "Schade + Diefstal",
        "planName": "Maandelijks",
        "invoicePeriodAmount": round(DAMAGE_PREMIUM[band] + THEFT_EXTRA[band], 2),
        "invoicePeriodLength": 1,
        "excessFeeDamage": EXCESS_DAMAGE[band],
        "excessFeeTheft": EXCESS_THEFT[band],
        "insuredComponents": {"damage": True, "liquidDamage": True, "theft": True},
    }
    return [damage, theft]


# --- Addresses -----------------------------------------------------------------------
# Made-up Dutch addresses for SearchAddress. Key: (zip code, house number).
ADDRESSES = {
    ("1234AB", "1"): {"street": "Voorbeeldstraat", "city": "Teststad"},
    ("1234AB", "2"): {"street": "Voorbeeldstraat", "city": "Teststad"},
    ("9876ZX", "42"): {"street": "Proeflaan", "city": "Demodorp"},
}
