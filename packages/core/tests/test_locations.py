from core.providers.dataforseo.locations import serp_language


def test_serp_language_spells_norwegian_as_serp_does() -> None:
    assert serp_language("nb") == "no"
    assert serp_language("zh-CN") == "zh-CN"
    assert serp_language("en") == "en"
