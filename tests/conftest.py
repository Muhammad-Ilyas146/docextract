import os
import tempfile
from pathlib import Path

# Configure the app for tests BEFORE it is imported anywhere.
_TMP = Path(tempfile.mkdtemp(prefix="docextract-tests-"))
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP / 'test.db'}"
os.environ["UPLOAD_DIR"] = str(_TMP / "uploads")
os.environ["EXTRACTOR"] = "regex"
os.environ["JWT_SECRET"] = "test-secret-that-is-long-enough-for-hs256"
os.environ["MAX_UPLOAD_MB"] = "1"

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from app import models  # noqa: E402,F401
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from eval.generate_samples import generate  # noqa: E402

SAMPLES_DIR = _TMP / "samples"


@pytest.fixture(scope="session")
def samples() -> dict[str, dict]:
    """Synthetic invoices + ground truth, generated once per test run."""
    return generate(SAMPLES_DIR, count=6, seed=1)


@pytest.fixture
def sample_pdf(samples) -> Path:
    return SAMPLES_DIR / next(name for name in samples if name.endswith("_us.pdf"))


@pytest.fixture(autouse=True)
async def _fresh_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def make_user(client: AsyncClient, email: str = "ilyas@example.com") -> dict[str, str]:
    password = "s3cure-password"
    r = await client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    r = await client.post("/auth/token", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
async def auth(client) -> dict[str, str]:
    return await make_user(client)
