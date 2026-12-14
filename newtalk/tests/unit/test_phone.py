import pytest

from newtalk.auth.phone import mask_phone, normalize_in_phone, phone_hash
from newtalk.config import settings


@pytest.mark.parametrize(
    "raw",
    [
        "9876543210",
        "+91 98765 43210",
        "+91-98765-43210",
        "09876543210",
        "0091 9876543210",
        "919876543210",
        " 98765 43210 ",
    ],
)
def test_normalizes_valid_indian_mobiles(raw):
    assert normalize_in_phone(raw) == "+919876543210"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "abc",
        "12345",
        "98765432",
        "98765432101",
        "5876543210",
        "+14155552671",
        "+91 1234567890",
    ],
)
def test_rejects_invalid(raw):
    with pytest.raises(ValueError, match="valid"):
        normalize_in_phone(raw)


def test_mask_hides_middle_digits():
    assert mask_phone("+919876543210") == "+91 ••••• ••210"


def test_phone_hash_is_stable_and_keyed(monkeypatch):
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", "pepper-a")
    a = phone_hash("+919876543210")
    assert a == phone_hash("+919876543210") and len(a) == 64
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", "pepper-b")
    assert phone_hash("+919876543210") != a


def test_phone_hash_needs_a_secret(monkeypatch):
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", None)
    monkeypatch.setattr(settings, "SESSION_SECRET", None)
    with pytest.raises(RuntimeError):
        phone_hash("+919876543210")


@pytest.mark.parametrize(
    "raw",
    [
        # leading ASCII 9 (valid mobile prefix) then 9 non-ASCII digits
        "9८७६५४३२१०",  # Devanagari
        "9٨٧٦٥٤٣٢١٠",  # Arabic-Indic
        "+91 9٨٧٦٥٤٣٢١٠",
    ],
)
def test_rejects_non_ascii_digits(raw):
    with pytest.raises(ValueError, match="valid"):
        normalize_in_phone(raw)
