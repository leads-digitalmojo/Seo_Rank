"""Countries DataForSEO Labs covers, with their location code and languages.

Copied from the free GET /v3/dataforseo_labs/locations_and_languages on 2026-12-03
(92 countries plus Hong Kong and Taiwan, which DataForSEO lists as regions). The list
changes rarely, so it lives in code instead of a Redis cache (docs/03). Re-check with
`make locations` and update this table if it prints differences.

Keyword research and domain overview only work for these countries, and only in the
languages listed for each (Labs rejects other pairs, for example German with "en").
"""

from typing import NamedTuple


class Location(NamedTuple):
    name: str
    code: int  # DataForSEO location_code (2000 + ISO 3166-1 numeric)
    languages: tuple[str, ...]  # Labs language codes, the first is the main one


LABS_LOCATIONS: dict[str, Location] = {
    "AE": Location("United Arab Emirates", 2784, ('ar', 'en')),
    "AL": Location("Albania", 2008, ('sq',)),
    "AM": Location("Armenia", 2051, ('hy',)),
    "AO": Location("Angola", 2024, ('pt',)),
    "AR": Location("Argentina", 2032, ('es',)),
    "AT": Location("Austria", 2040, ('de',)),
    "AU": Location("Australia", 2036, ('en',)),
    "AZ": Location("Azerbaijan", 2031, ('az',)),
    "BA": Location("Bosnia and Herzegovina", 2070, ('bs',)),
    "BD": Location("Bangladesh", 2050, ('bn',)),
    "BE": Location("Belgium", 2056, ('fr', 'nl', 'de')),
    "BF": Location("Burkina Faso", 2854, ('fr',)),
    "BG": Location("Bulgaria", 2100, ('bg',)),
    "BH": Location("Bahrain", 2048, ('ar',)),
    "BO": Location("Bolivia", 2068, ('es',)),
    "BR": Location("Brazil", 2076, ('pt',)),
    "CA": Location("Canada", 2124, ('en', 'fr')),
    "CH": Location("Switzerland", 2756, ('de', 'fr', 'it')),
    "CI": Location("Cote d'Ivoire", 2384, ('fr',)),
    "CL": Location("Chile", 2152, ('es',)),
    "CM": Location("Cameroon", 2120, ('fr',)),
    "CO": Location("Colombia", 2170, ('es',)),
    "CR": Location("Costa Rica", 2188, ('es',)),
    "CY": Location("Cyprus", 2196, ('el', 'en')),
    "CZ": Location("Czechia", 2203, ('cs',)),
    "DE": Location("Germany", 2276, ('de',)),
    "DK": Location("Denmark", 2208, ('da',)),
    "DZ": Location("Algeria", 2012, ('fr', 'ar')),
    "EC": Location("Ecuador", 2218, ('es',)),
    "EE": Location("Estonia", 2233, ('et',)),
    "EG": Location("Egypt", 2818, ('ar', 'en')),
    "ES": Location("Spain", 2724, ('es',)),
    "FI": Location("Finland", 2246, ('fi',)),
    "FR": Location("France", 2250, ('fr',)),
    "GB": Location("United Kingdom", 2826, ('en',)),
    "GH": Location("Ghana", 2288, ('en',)),
    "GR": Location("Greece", 2300, ('el', 'en')),
    "GT": Location("Guatemala", 2320, ('es',)),
    "HK": Location("Hong Kong", 2344, ('en', 'zh-TW')),
    "HR": Location("Croatia", 2191, ('hr',)),
    "HU": Location("Hungary", 2348, ('hu',)),
    "ID": Location("Indonesia", 2360, ('en', 'id')),
    "IE": Location("Ireland", 2372, ('en',)),
    "IL": Location("Israel", 2376, ('he', 'ar')),
    "IN": Location("India", 2356, ('en', 'hi')),
    "IT": Location("Italy", 2380, ('it',)),
    "JO": Location("Jordan", 2400, ('ar',)),
    "JP": Location("Japan", 2392, ('ja',)),
    "KE": Location("Kenya", 2404, ('en',)),
    "KH": Location("Cambodia", 2116, ('en',)),
    "KR": Location("South Korea", 2410, ('ko',)),
    "KZ": Location("Kazakhstan", 2398, ('ru',)),
    "LK": Location("Sri Lanka", 2144, ('en',)),
    "LT": Location("Lithuania", 2440, ('lt',)),
    "LV": Location("Latvia", 2428, ('lv',)),
    "MA": Location("Morocco", 2504, ('ar', 'fr')),
    "MC": Location("Monaco", 2492, ('fr',)),
    "MD": Location("Moldova", 2498, ('ro',)),
    "MK": Location("North Macedonia", 2807, ('mk',)),
    "MM": Location("Myanmar (Burma)", 2104, ('en',)),
    "MT": Location("Malta", 2470, ('en',)),
    "MX": Location("Mexico", 2484, ('es',)),
    "MY": Location("Malaysia", 2458, ('en', 'ms')),
    "NG": Location("Nigeria", 2566, ('en',)),
    "NI": Location("Nicaragua", 2558, ('es',)),
    "NL": Location("Netherlands", 2528, ('nl',)),
    "NO": Location("Norway", 2578, ('nb',)),
    "NZ": Location("New Zealand", 2554, ('en',)),
    "PA": Location("Panama", 2591, ('es',)),
    "PE": Location("Peru", 2604, ('es',)),
    "PH": Location("Philippines", 2608, ('en', 'tl')),
    "PK": Location("Pakistan", 2586, ('en', 'ur')),
    "PL": Location("Poland", 2616, ('pl',)),
    "PT": Location("Portugal", 2620, ('pt',)),
    "PY": Location("Paraguay", 2600, ('es',)),
    "RO": Location("Romania", 2642, ('ro',)),
    "RS": Location("Serbia", 2688, ('sr',)),
    "SA": Location("Saudi Arabia", 2682, ('ar', 'en')),
    "SE": Location("Sweden", 2752, ('sv',)),
    "SG": Location("Singapore", 2702, ('en', 'zh-CN')),
    "SI": Location("Slovenia", 2705, ('sl',)),
    "SK": Location("Slovakia", 2703, ('sk',)),
    "SN": Location("Senegal", 2686, ('fr',)),
    "SV": Location("El Salvador", 2222, ('es',)),
    "TH": Location("Thailand", 2764, ('th',)),
    "TN": Location("Tunisia", 2788, ('ar',)),
    "TR": Location("Turkiye", 2792, ('tr',)),
    "TW": Location("Taiwan", 2158, ('zh-TW',)),
    "UA": Location("Ukraine", 2804, ('uk', 'ru')),
    "US": Location("United States", 2840, ('en', 'es')),
    "UY": Location("Uruguay", 2858, ('es',)),
    "VE": Location("Venezuela", 2862, ('es',)),
    "VN": Location("Vietnam", 2704, ('en', 'vi')),
    "ZA": Location("South Africa", 2710, ('en',)),
}  # fmt: skip


def location_code(country: str) -> int:
    """Raise ValueError for a country Labs does not cover."""
    location = LABS_LOCATIONS.get(country.upper())
    if location is None:
        raise ValueError(f"Keyword data is not available for country {country.upper()!r}")
    return location.code


# Where the SERP API spells a Labs language differently (checked by `make locations`).
SERP_LANGUAGE_ALIASES = {"nb": "no"}


def serp_language(language: str) -> str:
    """The language code to send the SERP API: Labs' Norwegian "nb" is "no" there."""
    return SERP_LANGUAGE_ALIASES.get(language.lower(), language)


def labs_language(country: str, language: str) -> str:
    """Labs' own spelling of `language` for this country ("zh-cn" -> "zh-CN").
    Raise ValueError unless Labs has data for this country and language."""
    location_code(country)
    languages = LABS_LOCATIONS[country.upper()].languages
    for code in languages:
        if code.lower() == language.lower():
            return code
    raise ValueError(f"Keyword data for {country.upper()} is available in: {', '.join(languages)}")
