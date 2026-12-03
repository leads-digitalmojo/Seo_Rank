import pytest

from app.errors import ApiError
from app.services.projects import normalize_domain

from .test_orgs import create_org

NEW = {
    "name": "Main site",
    "domain": "https://WWW.Dhrona.ai/pricing?x=1",
    "country_code": "in",
    "language_code": "EN",
}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("example.com", "example.com"),
        ("https://Example.COM/path", "example.com"),
        ("www.example.co.uk.", "www.example.co.uk"),
        ("http://user:pw@shop.example.com:8080/", "shop.example.com"),
        ("bücher.de", "xn--bcher-kva.de"),
    ],
)
def test_normalize_domain(raw: str, expected: str) -> None:
    assert normalize_domain(raw) == expected


@pytest.mark.parametrize(
    "raw", ["", "localhost", "127.0.0.1", "http://", "not a domain", "-bad-.com", "a..com"]
)
def test_normalize_domain_rejects(raw: str) -> None:
    with pytest.raises(ApiError):
        normalize_domain(raw)


async def test_project_crud(api, make_user) -> None:
    owner = make_user()
    org = await create_org(api, owner)
    res = await api.post(f"/api/orgs/{org['id']}/projects", json=NEW, headers=owner.headers)
    assert res.status_code == 201, res.text
    project = res.json()
    assert (project["domain"], project["country_code"], project["language_code"]) == (
        "www.dhrona.ai",
        "IN",
        "en",
    )

    pid = project["id"]
    assert (await api.get(f"/api/projects/{pid}", headers=owner.headers)).json()[
        "name"
    ] == "Main site"
    res = await api.patch(f"/api/projects/{pid}", json={"name": "Renamed"}, headers=owner.headers)
    assert res.json()["name"] == "Renamed"

    listing = (await api.get(f"/api/orgs/{org['id']}/projects", headers=owner.headers)).json()
    assert [p["id"] for p in listing["items"]] == [pid]

    assert (await api.delete(f"/api/projects/{pid}", headers=owner.headers)).status_code == 204
    listing = (await api.get(f"/api/orgs/{org['id']}/projects", headers=owner.headers)).json()
    assert listing["items"] == []
    assert (await api.get(f"/api/projects/{pid}", headers=owner.headers)).status_code == 404


async def test_invalid_project_input(api, make_user) -> None:
    owner = make_user()
    org = await create_org(api, owner)
    bad = [NEW | {"domain": "localhost"}, NEW | {"country_code": "IND"}, NEW | {"name": ""}]
    for body in bad:
        res = await api.post(f"/api/orgs/{org['id']}/projects", json=body, headers=owner.headers)
        assert res.status_code == 422, body
        assert res.json()["error"]["code"] == "validation_error"
