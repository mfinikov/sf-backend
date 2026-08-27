from contextlib import contextmanager

import pytest
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import IntegrityError

from app.database import engine

BASE = "/api/v1/contacts"

WORK = {
    "type": "Work",
    "street": "1 Market St, Suite 400",
    "city": "San Francisco",
    "state": "CA",
    "postal_code": "94105",
    "country": "USA",
}
HOME = {"type": "Home", "city": "London", "country": "UK"}


@contextmanager
def executed_statements():
    """Collect the SQL issued inside the block, so query counts can be asserted."""
    statements: list[str] = []

    def record(_conn, _cursor, statement, _params, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_addresses_live_in_their_own_table_with_a_foreign_key(client):
    """The relationship is a real table, not extra columns or a JSON blob."""
    inspector = inspect(engine)
    assert "addresses" in inspector.get_table_names()

    columns = {column["name"] for column in inspector.get_columns("addresses")}
    assert {"id", "contact_id", "type", "street", "city", "state", "postal_code", "country"} <= columns

    contact_columns = {column["name"] for column in inspector.get_columns("contacts")}
    assert not contact_columns & {"address", "address2", "addresses", "city", "postal_code"}

    foreign_keys = inspector.get_foreign_keys("addresses")
    assert len(foreign_keys) == 1
    assert foreign_keys[0]["referred_table"] == "contacts"
    assert foreign_keys[0]["constrained_columns"] == ["contact_id"]

    # The type allow-list is a schema constraint, not only a Pydantic rule.
    checks = " ".join(check["sqltext"] for check in inspector.get_check_constraints("addresses"))
    for member in ("Home", "Work", "Other"):
        assert member in checks


def test_the_database_rejects_an_unknown_address_type(client, payload):
    """Bypassing the API entirely still cannot store a type outside the enum."""
    contact_id = client.post(BASE, json=payload).json()["id"]

    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                text("INSERT INTO addresses (contact_id, type, city) VALUES (:id, 'Holiday', 'Nice')"),
                {"id": contact_id},
            )


def test_the_foreign_key_cascades_without_the_orm(client, payload):
    """Deleting the row directly still takes the addresses, not just ORM deletes."""
    contact_id = client.post(BASE, json={**payload, "addresses": [WORK, HOME]}).json()["id"]

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM contacts WHERE id = :id"), {"id": contact_id})
        orphans = connection.execute(
            text("SELECT COUNT(*) FROM addresses WHERE contact_id = :id"), {"id": contact_id}
        ).scalar_one()

    assert orphans == 0


def test_contact_defaults_to_no_addresses(client, payload):
    body = client.post(BASE, json={**payload, "addresses": []}).json()
    assert body["addresses"] == []


def test_contact_holds_many_addresses_each_with_its_own_type(client, payload):
    created = client.post(BASE, json={**payload, "addresses": [WORK, HOME]})
    assert created.status_code == 201

    addresses = created.json()["addresses"]
    assert [address["type"] for address in addresses] == ["Work", "Home"]
    assert addresses[0]["street"] == "1 Market St, Suite 400"
    assert addresses[1]["city"] == "London"
    # Each row is independently addressable.
    assert addresses[0]["id"] != addresses[1]["id"]


def test_several_addresses_may_share_a_type(client, payload):
    """Two offices is a normal situation, not a conflict."""
    second_office = {**WORK, "city": "Oakland"}
    body = client.post(BASE, json={**payload, "addresses": [WORK, second_office]}).json()

    assert [address["city"] for address in body["addresses"]] == ["San Francisco", "Oakland"]


def test_address_type_is_constrained(client, payload):
    response = client.post(BASE, json={**payload, "addresses": [{**HOME, "type": "Holiday"}]})
    assert response.status_code == 422


def test_address_type_defaults_to_home(client, payload):
    body = client.post(BASE, json={**payload, "addresses": [{"city": "Paris"}]}).json()
    assert body["addresses"][0]["type"] == "Home"


def test_completely_blank_address_is_rejected(client, payload):
    response = client.post(BASE, json={**payload, "addresses": [{"type": "Home"}]})
    assert response.status_code == 422
    assert "at least one of" in response.text


def test_blank_address_parts_normalise_to_null(client, payload):
    body = client.post(BASE, json={**payload, "addresses": [{"city": "  Paris  ", "state": "   "}]}).json()

    assert body["addresses"][0]["city"] == "Paris"
    assert body["addresses"][0]["state"] is None


def test_too_many_addresses_is_rejected(client, payload):
    response = client.post(BASE, json={**payload, "addresses": [HOME] * 21})
    assert response.status_code == 422


def test_put_replaces_the_whole_collection(client, payload):
    contact_id = client.post(BASE, json={**payload, "addresses": [WORK, HOME]}).json()["id"]

    replaced = client.put(f"{BASE}/{contact_id}", json={**payload, "addresses": [HOME]})
    assert replaced.status_code == 200
    assert [address["type"] for address in replaced.json()["addresses"]] == ["Home"]

    # The dropped row is gone, not merely detached.
    with engine.connect() as connection:
        remaining = connection.execute(text("SELECT COUNT(*) FROM addresses")).scalar_one()
    assert remaining == 1


def test_put_without_addresses_clears_them(client, payload):
    """`PUT` is a full replacement, and the collection is part of the body."""
    contact_id = client.post(BASE, json={**payload, "addresses": [WORK]}).json()["id"]

    replaced = client.put(f"{BASE}/{contact_id}", json={**payload, "addresses": []})
    assert replaced.json()["addresses"] == []


def test_patch_leaves_addresses_alone(client, payload):
    contact_id = client.post(BASE, json={**payload, "addresses": [WORK, HOME]}).json()["id"]

    patched = client.patch(f"{BASE}/{contact_id}", json={"job_title": "Countess"})
    assert len(patched.json()["addresses"]) == 2


def test_patch_with_an_empty_list_removes_them(client, payload):
    contact_id = client.post(BASE, json={**payload, "addresses": [WORK]}).json()["id"]

    patched = client.patch(f"{BASE}/{contact_id}", json={"addresses": []})
    assert patched.json()["addresses"] == []


def test_deleting_a_contact_deletes_its_addresses(client, payload):
    contact_id = client.post(BASE, json={**payload, "addresses": [WORK, HOME]}).json()["id"]

    assert client.delete(f"{BASE}/{contact_id}").status_code == 204

    with engine.connect() as connection:
        orphans = connection.execute(
            text("SELECT COUNT(*) FROM addresses WHERE contact_id = :id"), {"id": contact_id}
        ).scalar_one()
    assert orphans == 0


def test_list_loads_addresses_without_a_query_per_contact(client, payload):
    """selectin loading keeps the list endpoint flat as the collection grows."""
    for index in range(6):
        client.post(BASE, json={**payload, "email": f"user{index}@example.com", "addresses": [WORK, HOME]})

    with executed_statements() as statements:
        response = client.get(BASE)

    assert response.status_code == 200
    assert all(len(item["addresses"]) == 2 for item in response.json()["items"])

    address_queries = [statement for statement in statements if "FROM addresses" in statement]
    assert len(address_queries) == 1, address_queries
