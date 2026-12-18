from tests.conftest import make_user


async def upload(client, headers, path):
    with open(path, "rb") as f:
        return await client.post(
            "/documents", headers=headers, files={"file": (path.name, f, "application/pdf")}
        )


async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


async def test_upload_and_extract(client, auth, sample_pdf, samples):
    r = await upload(client, auth, sample_pdf)
    assert r.status_code == 202
    doc_id = r.json()["id"]

    # The background task has run by the time the test client returns.
    r = await client.get(f"/documents/{doc_id}", headers=auth)
    body = r.json()
    assert body["status"] == "done", body
    assert body["extractor"] == "regex"

    truth = samples[sample_pdf.name]
    assert body["data"]["invoice_number"] == truth["invoice_number"]
    assert body["data"]["total"] == truth["total"]
    assert len(body["data"]["line_items"]) == len(truth["line_items"])
    assert body["warnings"] == []
    assert body["processing_ms"] is not None


async def test_rejects_non_pdf(client, auth, tmp_path):
    fake = tmp_path / "notes.pdf"
    fake.write_text("this is not a pdf")  # right extension, wrong content
    r = await upload(client, auth, fake)
    assert r.status_code == 415


async def test_rejects_oversized_file(client, auth, tmp_path):
    big = tmp_path / "big.pdf"
    big.write_bytes(b"%PDF-" + b"0" * (2 * 1024 * 1024))  # limit is 1 MB in tests
    r = await upload(client, auth, big)
    assert r.status_code == 413


async def test_users_cannot_see_each_others_documents(client, auth, sample_pdf):
    doc_id = (await upload(client, auth, sample_pdf)).json()["id"]
    other = await make_user(client, "other@example.com")

    assert (await client.get(f"/documents/{doc_id}", headers=other)).status_code == 404
    assert (await client.delete(f"/documents/{doc_id}", headers=other)).status_code == 404
    assert (await client.get("/documents", headers=other)).json()["total"] == 0


async def test_list_pagination_and_status_filter(client, auth, sample_pdf):
    for _ in range(3):
        await upload(client, auth, sample_pdf)

    page = (await client.get("/documents?limit=2&offset=0", headers=auth)).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2

    done = (await client.get("/documents?status=done", headers=auth)).json()
    assert done["total"] == 3
    failed = (await client.get("/documents?status=failed", headers=auth)).json()
    assert failed["total"] == 0


async def test_reprocess_and_delete(client, auth, sample_pdf):
    doc_id = (await upload(client, auth, sample_pdf)).json()["id"]

    r = await client.post(f"/documents/{doc_id}/reprocess", headers=auth)
    assert r.status_code == 202
    assert (await client.get(f"/documents/{doc_id}", headers=auth)).json()["status"] == "done"

    assert (await client.delete(f"/documents/{doc_id}", headers=auth)).status_code == 204
    assert (await client.get(f"/documents/{doc_id}", headers=auth)).status_code == 404


async def test_pdf_without_text_fails_cleanly(client, auth, tmp_path):
    from reportlab.pdfgen import canvas

    blank = tmp_path / "scan.pdf"
    c = canvas.Canvas(str(blank))
    c.showPage()
    c.save()

    doc_id = (await upload(client, auth, blank)).json()["id"]
    body = (await client.get(f"/documents/{doc_id}", headers=auth)).json()
    assert body["status"] == "failed"
    assert "no text layer" in body["error"]
