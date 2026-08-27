import base64

from app.schemas import ALLOWED_PHOTO_MEDIA_TYPES, MAX_PHOTO_BYTES

BASE = "/api/v1/contacts"

# 1x1 transparent PNG.
PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _data_url(media_type: str, raw: bytes) -> str:
    return f"data:{media_type};base64,{base64.b64encode(raw).decode()}"


def test_photo_is_optional(client, payload):
    body = client.post(BASE, json=payload).json()
    assert body["photo"] is None


def test_photo_round_trips(client, payload):
    created = client.post(BASE, json={**payload, "photo": PNG})
    assert created.status_code == 201
    assert created.json()["photo"] == PNG

    fetched = client.get(f"{BASE}/{created.json()['id']}")
    assert fetched.json()["photo"] == PNG


def test_photo_appears_in_list_responses(client, payload):
    client.post(BASE, json={**payload, "photo": PNG})
    items = client.get(BASE).json()["items"]
    assert items[0]["photo"] == PNG


def test_blank_photo_is_stored_as_null(client, payload):
    body = client.post(BASE, json={**payload, "photo": "   "}).json()
    assert body["photo"] is None


def test_photo_must_be_a_data_url(client, payload):
    response = client.post(BASE, json={**payload, "photo": "https://example.com/ada.png"})
    assert response.status_code == 422


def test_photo_rejects_invalid_base64(client, payload):
    response = client.post(BASE, json={**payload, "photo": "data:image/png;base64,not base64!"})
    assert response.status_code == 422


def test_photo_rejects_svg(client, payload):
    """SVG can carry script, so it is not an acceptable avatar source."""
    svg = _data_url("image/svg+xml", b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    response = client.post(BASE, json={**payload, "photo": svg})
    assert response.status_code == 422
    assert "not supported" in response.text


def test_photo_rejects_non_image_media_type(client, payload):
    response = client.post(BASE, json={**payload, "photo": _data_url("text/html", b"<b>hi</b>")})
    assert response.status_code == 422


def test_photo_rejects_oversized_payload(client, payload):
    too_big = _data_url("image/png", b"\x00" * (MAX_PHOTO_BYTES + 1))
    response = client.post(BASE, json={**payload, "photo": too_big})
    assert response.status_code == 422


def test_photo_accepts_every_allowed_media_type(client, payload):
    for index, media_type in enumerate(ALLOWED_PHOTO_MEDIA_TYPES):
        response = client.post(
            BASE,
            json={
                **payload,
                "email": f"ada{index}@example.com",
                "photo": _data_url(media_type, b"\x89PNG\r\n"),
            },
        )
        assert response.status_code == 201, media_type


def test_put_without_photo_clears_it(client, payload):
    """`PUT` is a full replacement — an omitted photo is intentionally dropped."""
    contact_id = client.post(BASE, json={**payload, "photo": PNG}).json()["id"]

    replaced = client.put(f"{BASE}/{contact_id}", json=payload)
    assert replaced.status_code == 200
    assert replaced.json()["photo"] is None


def test_put_keeps_photo_when_it_is_sent_back(client, payload):
    contact_id = client.post(BASE, json={**payload, "photo": PNG}).json()["id"]

    replaced = client.put(f"{BASE}/{contact_id}", json={**payload, "photo": PNG})
    assert replaced.json()["photo"] == PNG


def test_patch_leaves_photo_untouched(client, payload):
    contact_id = client.post(BASE, json={**payload, "photo": PNG}).json()["id"]

    patched = client.patch(f"{BASE}/{contact_id}", json={"job_title": "Countess"})
    assert patched.json()["photo"] == PNG


def test_patch_null_removes_photo(client, payload):
    contact_id = client.post(BASE, json={**payload, "photo": PNG}).json()["id"]

    patched = client.patch(f"{BASE}/{contact_id}", json={"photo": None})
    assert patched.json()["photo"] is None
