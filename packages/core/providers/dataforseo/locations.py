"""Country code -> DataForSEO location code.

DataForSEO's country location codes are 2000 + the ISO 3166-1 numeric code
(United States 840 -> 2840, India 356 -> 2356). This short table covers the
markets we work in; M3 replaces it with the cached appendix location list.
"""

ISO_NUMERIC = {
    "US": 840, "GB": 826, "IN": 356, "CA": 124, "AU": 36, "NZ": 554, "IE": 372,
    "SG": 702, "AE": 784, "SA": 682, "DE": 276, "FR": 250, "ES": 724, "IT": 380,
    "NL": 528, "BE": 56, "SE": 752, "NO": 578, "DK": 208, "FI": 246, "PL": 616,
    "PT": 620, "CH": 756, "AT": 40, "BR": 76, "MX": 484, "AR": 32, "ZA": 710,
    "JP": 392, "KR": 410, "ID": 360, "MY": 458, "PH": 608, "TH": 764, "VN": 704,
}  # fmt: skip


def location_code(country: str) -> int:
    """Raise ValueError for a country we have no code for."""
    numeric = ISO_NUMERIC.get(country.upper())
    if numeric is None:
        raise ValueError(f"unsupported country {country!r}")
    return 2000 + numeric
