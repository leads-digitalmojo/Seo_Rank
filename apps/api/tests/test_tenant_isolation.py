"""CLAUDE.md rule 1: org A's ids are invisible to a user from org B (always 404, never 403)."""

import uuid

import pytest

from .test_orgs import create_org

PROJECT = {"name": "A site", "domain": "a.example.com", "country_code": "IN", "language_code": "en"}


@pytest.fixture
async def two_orgs(api, make_user):
    alice, bob = make_user(), make_user()
    org_a = await create_org(api, alice, "Org A")
    await create_org(api, bob, "Org B")
    res = await api.post(f"/api/orgs/{org_a['id']}/projects", json=PROJECT, headers=alice.headers)
    return {"alice": alice, "bob": bob, "org_a": org_a["id"], "project_a": res.json()["id"]}


ENDPOINTS = [
    ("GET", "/api/orgs/{org}", None),
    ("PATCH", "/api/orgs/{org}", {"name": "hacked"}),
    ("GET", "/api/orgs/{org}/members", None),
    ("PATCH", "/api/orgs/{org}/members/{alice}", {"role": "viewer"}),
    ("DELETE", "/api/orgs/{org}/members/{alice}", None),
    ("POST", "/api/orgs/{org}/invitations", {"email": "bob2@example.com", "role": "owner"}),
    ("GET", "/api/orgs/{org}/projects", None),
    ("POST", "/api/orgs/{org}/projects", PROJECT),
    ("GET", "/api/projects/{project}", None),
    ("PATCH", "/api/projects/{project}", {"name": "hacked"}),
    ("DELETE", "/api/projects/{project}", None),
    ("GET", "/api/orgs/{org}/usage", None),
    ("GET", "/api/orgs/{org}/usage/summary", None),
    ("GET", "/api/orgs/{org}/usage/export.csv", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS)
async def test_other_org_gets_404(api, two_orgs, method, path, body) -> None:
    url = path.format(
        org=two_orgs["org_a"], project=two_orgs["project_a"], alice=two_orgs["alice"].id
    )
    res = await api.request(method, url, json=body, headers=two_orgs["bob"].headers)
    assert res.status_code == 404, (method, url, res.text)
    assert res.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS)
async def test_unknown_ids_get_404(api, two_orgs, method, path, body) -> None:
    url = path.format(org=uuid.uuid4(), project=uuid.uuid4(), alice=uuid.uuid4())
    res = await api.request(method, url, json=body, headers=two_orgs["alice"].headers)
    assert res.status_code == 404


async def test_nothing_changed_after_attacks(api, two_orgs) -> None:
    alice = two_orgs["alice"]
    org = (await api.get(f"/api/orgs/{two_orgs['org_a']}", headers=alice.headers)).json()
    assert org["name"] == "Org A"
    project = (
        await api.get(f"/api/projects/{two_orgs['project_a']}", headers=alice.headers)
    ).json()
    assert project["name"] == "A site"


async def test_me_lists_only_own_orgs(api, two_orgs) -> None:
    me = (await api.get("/api/me", headers=two_orgs["bob"].headers)).json()
    assert [o["name"] for o in me["organizations"]] == ["Org B"]
