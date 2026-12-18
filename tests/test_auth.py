from tests.conftest import make_user


async def test_register_login_and_me(client):
    headers = await make_user(client, "Someone@Example.com")
    r = await client.get("/auth/me", headers=headers)
    assert r.status_code == 200
    assert r.json()["email"] == "someone@example.com"  # emails are normalised


async def test_duplicate_email_rejected(client):
    await make_user(client, "dup@example.com")
    r = await client.post(
        "/auth/register", json={"email": "DUP@example.com", "password": "another-password"}
    )
    assert r.status_code == 409


async def test_short_password_rejected(client):
    r = await client.post("/auth/register", json={"email": "a@example.com", "password": "short"})
    assert r.status_code == 422


async def test_wrong_password(client):
    await make_user(client, "x@example.com")
    r = await client.post(
        "/auth/token", data={"username": "x@example.com", "password": "nope-nope"}
    )
    assert r.status_code == 401


async def test_protected_routes_need_token(client):
    assert (await client.get("/documents")).status_code == 401
    r = await client.get("/documents", headers={"Authorization": "Bearer not-a-real-token"})
    assert r.status_code == 401
