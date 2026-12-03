import httpx


async def create_org(api: httpx.AsyncClient, user, name: str = "Acme") -> dict:
    res = await api.post("/api/orgs", json={"name": name}, headers=user.headers)
    assert res.status_code == 201, res.text
    return res.json()


async def test_create_org_makes_creator_owner(api: httpx.AsyncClient, make_user) -> None:
    owner = make_user()
    org = await create_org(api, owner, "Dhrona AI")
    assert org["role"] == "owner"
    assert org["slug"].startswith("dhrona-ai-")
    assert float(org["monthly_budget_usd"]) == 100.0
    me = (await api.get("/api/me", headers=owner.headers)).json()
    assert [o["id"] for o in me["organizations"]] == [org["id"]]


async def test_owner_sets_budget_admin_cannot(api: httpx.AsyncClient, make_user) -> None:
    owner, admin = make_user(), make_user()
    org = await create_org(api, owner)
    await add_member(api, owner, admin, org["id"], "admin")

    res = await api.patch(
        f"/api/orgs/{org['id']}", json={"monthly_budget_usd": 250}, headers=owner.headers
    )
    assert res.status_code == 200 and float(res.json()["monthly_budget_usd"]) == 250
    res = await api.patch(
        f"/api/orgs/{org['id']}", json={"monthly_budget_usd": 999}, headers=admin.headers
    )
    assert res.status_code == 403
    res = await api.patch(f"/api/orgs/{org['id']}", json={"name": "Renamed"}, headers=admin.headers)
    assert res.status_code == 200 and res.json()["name"] == "Renamed"


async def test_negative_budget_rejected(api: httpx.AsyncClient, make_user) -> None:
    owner = make_user()
    org = await create_org(api, owner)
    res = await api.patch(
        f"/api/orgs/{org['id']}", json={"monthly_budget_usd": -1}, headers=owner.headers
    )
    assert res.status_code == 422


async def add_member(api: httpx.AsyncClient, inviter, invitee, org_id: str, role: str) -> None:
    res = await api.post(
        f"/api/orgs/{org_id}/invitations",
        json={"email": invitee.email, "role": role},
        headers=inviter.headers,
    )
    assert res.status_code == 201, res.text
    token = res.json()["accept_url"].rsplit("/", 1)[-1]
    res = await api.post(f"/api/invitations/{token}/accept", headers=invitee.headers)
    assert res.status_code == 200, res.text


async def test_members_list(api: httpx.AsyncClient, make_user) -> None:
    owner, member = make_user(), make_user()
    org = await create_org(api, owner)
    await add_member(api, owner, member, org["id"], "member")
    res = await api.get(f"/api/orgs/{org['id']}/members", headers=member.headers)
    assert res.status_code == 200
    roles = {m["email"]: m["role"] for m in res.json()["items"]}
    assert roles == {owner.email: "owner", member.email: "member"}


async def test_members_pagination(api: httpx.AsyncClient, make_user) -> None:
    owner = make_user()
    org = await create_org(api, owner)
    for _ in range(3):
        await add_member(api, owner, make_user(), org["id"], "viewer")
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = (
            await api.get(f"/api/orgs/{org['id']}/members", params=params, headers=owner.headers)
        ).json()
        seen += [m["user_id"] for m in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == 4 and len(set(seen)) == 4


# ---- role rules (docs/09)


async def test_last_owner_cannot_be_demoted_or_removed(api: httpx.AsyncClient, make_user) -> None:
    owner = make_user()
    org = await create_org(api, owner)
    url = f"/api/orgs/{org['id']}/members/{owner.id}"
    res = await api.patch(url, json={"role": "admin"}, headers=owner.headers)
    assert res.status_code == 409 and res.json()["error"]["code"] == "last_owner"
    res = await api.delete(url, headers=owner.headers)
    assert res.status_code == 409


async def test_owner_can_step_down_when_another_owner_exists(
    api: httpx.AsyncClient, make_user
) -> None:
    a, b = make_user(), make_user()
    org = await create_org(api, a)
    await add_member(api, a, b, org["id"], "owner")
    res = await api.patch(
        f"/api/orgs/{org['id']}/members/{a.id}", json={"role": "member"}, headers=a.headers
    )
    assert res.status_code == 200 and res.json()["role"] == "member"


async def test_admin_limits(api: httpx.AsyncClient, make_user) -> None:
    owner, admin, member, other_admin = make_user(), make_user(), make_user(), make_user()
    org = await create_org(api, owner)
    oid = org["id"]
    await add_member(api, owner, admin, oid, "admin")
    await add_member(api, owner, member, oid, "member")
    await add_member(api, owner, other_admin, oid, "admin")

    # admin can move member <-> viewer
    res = await api.patch(
        f"/api/orgs/{oid}/members/{member.id}", json={"role": "viewer"}, headers=admin.headers
    )
    assert res.status_code == 200
    # admin cannot promote to admin or owner
    for role in ("admin", "owner"):
        res = await api.patch(
            f"/api/orgs/{oid}/members/{member.id}", json={"role": role}, headers=admin.headers
        )
        assert res.status_code == 403
    # admin cannot change or remove an owner or another admin
    for target in (owner, other_admin):
        res = await api.patch(
            f"/api/orgs/{oid}/members/{target.id}", json={"role": "viewer"}, headers=admin.headers
        )
        assert res.status_code == 403
        assert (
            await api.delete(f"/api/orgs/{oid}/members/{target.id}", headers=admin.headers)
        ).status_code == 403
    # admin cannot invite admins or owners, but can invite members
    for role in ("admin", "owner"):
        res = await api.post(
            f"/api/orgs/{oid}/invitations",
            json={"email": "x@example.com", "role": role},
            headers=admin.headers,
        )
        assert res.status_code == 403
    res = await api.post(
        f"/api/orgs/{oid}/invitations",
        json={"email": "x@example.com", "role": "member"},
        headers=admin.headers,
    )
    assert res.status_code == 201
    # admin can remove a viewer
    assert (
        await api.delete(f"/api/orgs/{oid}/members/{member.id}", headers=admin.headers)
    ).status_code == 204


async def test_member_and_viewer_cannot_manage(api: httpx.AsyncClient, make_user) -> None:
    owner, member, viewer = make_user(), make_user(), make_user()
    org = await create_org(api, owner)
    oid = org["id"]
    await add_member(api, owner, member, oid, "member")
    await add_member(api, owner, viewer, oid, "viewer")
    for user in (member, viewer):
        assert (
            await api.patch(f"/api/orgs/{oid}", json={"name": "x"}, headers=user.headers)
        ).status_code == 403
        assert (
            await api.post(
                f"/api/orgs/{oid}/invitations",
                json={"email": "y@example.com"},
                headers=user.headers,
            )
        ).status_code == 403
        assert (
            await api.patch(
                f"/api/orgs/{oid}/members/{owner.id}", json={"role": "viewer"}, headers=user.headers
            )
        ).status_code == 403
        assert (
            await api.post(
                f"/api/orgs/{oid}/projects",
                json={
                    "name": "S",
                    "domain": "example.com",
                    "country_code": "IN",
                    "language_code": "en",
                },
                headers=user.headers,
            )
        ).status_code == 403
        # but they can read
        assert (await api.get(f"/api/orgs/{oid}/projects", headers=user.headers)).status_code == 200
