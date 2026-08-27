import base64
import binascii
import re
from datetime import datetime, timezone
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from app.models import AddressType

# A profile photo is stored inline as a base64 data URL rather than a file, so
# the payload has to be validated before it reaches the database.
MAX_PHOTO_BYTES = 1024 * 1024

# A generous ceiling that still stops a single request from writing unbounded rows.
MAX_ADDRESSES = 20

# Raster formats only. SVG is deliberately excluded: it is a script-carrying
# document, not an image, and it has no place in an <img> we render back.
ALLOWED_PHOTO_MEDIA_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp")

_PHOTO_DATA_URL = re.compile(r"data:(?P<media_type>[\w.+-]+/[\w.+-]+);base64,(?P<payload>[A-Za-z0-9+/]+={0,2})")

# 1x1 transparent PNG — small enough to keep the OpenAPI examples readable.
_EXAMPLE_PHOTO = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _validate_photo(value: str | None) -> str | None:
    """Accept only a reasonably sized base64 data URL for an allow-listed raster image."""
    if value is None:
        return None

    value = value.strip()
    if not value:
        return None

    match = _PHOTO_DATA_URL.fullmatch(value)
    if match is None:
        raise ValueError("Photo must be a base64 image data URL, e.g. 'data:image/png;base64,iVBORw0...'")

    media_type = match["media_type"].lower()
    if media_type not in ALLOWED_PHOTO_MEDIA_TYPES:
        allowed = ", ".join(ALLOWED_PHOTO_MEDIA_TYPES)
        raise ValueError(f"Photo type '{media_type}' is not supported. Use one of: {allowed}")

    try:
        decoded = base64.b64decode(match["payload"], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Photo is not valid base64") from exc

    if not decoded:
        raise ValueError("Photo is empty")
    if len(decoded) > MAX_PHOTO_BYTES:
        raise ValueError(f"Photo must be {MAX_PHOTO_BYTES // 1024} KB or smaller once decoded")

    return value


PhotoDataUrl = Annotated[str | None, AfterValidator(_validate_photo)]


class AddressBase(BaseModel):
    """One postal address. Every part is optional, but it cannot be entirely blank."""

    type: AddressType = Field(
        default=AddressType.HOME,
        description=f"What the address is for. One of: {', '.join(member.value for member in AddressType)}.",
        examples=[AddressType.WORK],
    )
    street: str | None = Field(
        default=None,
        max_length=300,
        description="Street address, including unit or suite.",
        examples=["1 Market St, Suite 400"],
    )
    city: str | None = Field(default=None, max_length=120, description="City or locality.", examples=["San Francisco"])
    state: str | None = Field(
        default=None,
        max_length=120,
        description="State, province, or region.",
        examples=["CA"],
    )
    postal_code: str | None = Field(
        default=None,
        max_length=20,
        description="Postal or ZIP code.",
        examples=["94105"],
    )
    country: str | None = Field(default=None, max_length=120, description="Country name.", examples=["USA"])

    @field_validator("street", "city", "state", "postal_code", "country")
    @classmethod
    def _blank_to_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @model_validator(mode="after")
    def _reject_empty_address(self) -> "AddressBase":
        if not any((self.street, self.city, self.state, self.postal_code, self.country)):
            raise ValueError("An address needs at least one of: street, city, state, postal_code, country")
        return self


class AddressCreate(AddressBase):
    """One address inside a contact write. Ids are assigned by the server."""


class AddressRead(AddressBase):
    """A stored address."""

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(description="Server-assigned identifier.", examples=[1])


class ContactBase(BaseModel):
    """Fields shared by every contact request and response."""

    first_name: str = Field(
        min_length=1,
        max_length=100,
        description="Given name. Required, must not be blank.",
        examples=["Ada"],
    )
    last_name: str = Field(
        min_length=1,
        max_length=100,
        description="Family name. Required, must not be blank.",
        examples=["Lovelace"],
    )
    email: EmailStr = Field(
        max_length=320,
        description=(
            "Primary email address. Required and unique across all contacts; "
            "compared case-insensitively and stored lowercased."
        ),
        examples=["ada@example.com"],
    )
    phone: str | None = Field(
        default=None,
        max_length=40,
        description="Phone number. Stored verbatim — any format is accepted.",
        examples=["+1-415-555-0101"],
    )
    photo: PhotoDataUrl = Field(
        default=None,
        description=(
            "Profile photo as a base64 image data URL "
            f"({', '.join(ALLOWED_PHOTO_MEDIA_TYPES)}), at most "
            f"{MAX_PHOTO_BYTES // 1024} KB decoded. Omit or send `null` for no photo."
        ),
        examples=[_EXAMPLE_PHOTO],
    )
    company: str | None = Field(
        default=None,
        max_length=200,
        description="Employer or organisation name.",
        examples=["Analytical Engines"],
    )
    job_title: str | None = Field(
        default=None,
        max_length=200,
        description="Role held at the company.",
        examples=["Mathematician"],
    )
    addresses: list[AddressCreate] = Field(
        default_factory=list,
        max_length=MAX_ADDRESSES,
        description=(
            "Every address the contact has, in order. Each carries its own type, "
            f"so a contact can hold several of the same kind. At most {MAX_ADDRESSES}."
        ),
    )
    notes: str | None = Field(
        default=None,
        description="Free-form notes about the contact. No length limit.",
        examples=["Met at the SF hackathon."],
    )


_FULL_EXAMPLE = {
    "first_name": "Ada",
    "last_name": "Lovelace",
    "email": "ada@example.com",
    "phone": "+1-415-555-0101",
    "photo": _EXAMPLE_PHOTO,
    "company": "Analytical Engines",
    "job_title": "Mathematician",
    "addresses": [
        {
            "type": "Work",
            "street": "1 Market St, Suite 400",
            "city": "San Francisco",
            "state": "CA",
            "postal_code": "94105",
            "country": "USA",
        },
        {"type": "Home", "city": "London", "country": "UK"},
    ],
    "notes": "Met at the SF hackathon.",
}
_MINIMAL_EXAMPLE = {"first_name": "Grace", "last_name": "Hopper", "email": "grace@example.com"}


class ContactCreate(ContactBase):
    """Body of `POST /api/v1/contacts`. Only the two names and email are required."""

    model_config = ConfigDict(json_schema_extra={"examples": [_FULL_EXAMPLE, _MINIMAL_EXAMPLE]})


class ContactReplace(ContactBase):
    """
    Body of `PUT /api/v1/contacts/{contact_id}`.

    This is a full replacement: any optional field you omit is set back to `null`.
    Use `PATCH` if you only want to change some fields.
    """

    model_config = ConfigDict(json_schema_extra={"examples": [_FULL_EXAMPLE]})


class ContactUpdate(BaseModel):
    """
    Body of `PATCH /api/v1/contacts/{contact_id}`.

    Every field is optional. Only the fields actually present in the request are
    written; omitted fields keep their current value. Sending an explicit `null`
    clears that field.
    """

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"phone": "+1-415-555-0199", "job_title": "Chief Engineer"}]}
    )

    first_name: str | None = Field(default=None, min_length=1, max_length=100, description="New given name.")
    last_name: str | None = Field(default=None, min_length=1, max_length=100, description="New family name.")
    email: EmailStr | None = Field(
        default=None,
        max_length=320,
        description="New email address. Must not belong to another contact.",
    )
    phone: str | None = Field(default=None, max_length=40, description="New phone number.")
    photo: PhotoDataUrl = Field(
        default=None,
        description="New profile photo as a base64 image data URL. Send `null` to remove it.",
    )
    company: str | None = Field(default=None, max_length=200, description="New company.")
    job_title: str | None = Field(default=None, max_length=200, description="New job title.")
    addresses: list[AddressCreate] | None = Field(
        default=None,
        max_length=MAX_ADDRESSES,
        description=(
            "Replaces the whole collection. Omit it to leave the existing addresses "
            "alone; send `[]` to remove them all."
        ),
    )
    notes: str | None = Field(default=None, description="New notes; replaces the existing text.")


class ContactRead(ContactBase):
    """A stored contact, as returned by every contact endpoint."""

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    **_FULL_EXAMPLE,
                    "id": 1,
                    "full_name": "Ada Lovelace",
                    "created_at": "2026-08-19T16:22:58.189507Z",
                    "updated_at": "2026-08-19T16:22:58.189511Z",
                }
            ]
        },
    )

    id: int = Field(description="Server-assigned identifier.", examples=[1])
    addresses: list[AddressRead] = Field(
        default_factory=list,
        description="Stored addresses, in insertion order, each with its own id.",
    )
    created_at: datetime = Field(
        description="UTC timestamp of when the contact was created.",
        examples=["2026-08-19T16:22:58.189507Z"],
    )
    updated_at: datetime = Field(
        description="UTC timestamp of the last modification.",
        examples=["2026-08-19T16:22:58.189511Z"],
    )

    @field_validator("created_at", "updated_at")
    @classmethod
    def _as_utc(cls, value: datetime) -> datetime:
        # SQLite discards tzinfo on write; the stored values are UTC, so label
        # them as such rather than emitting an ambiguous naive timestamp.
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value

    @computed_field(description="Convenience concatenation of first and last name.", examples=["Ada Lovelace"])
    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class ContactPage(BaseModel):
    """One page of contacts plus the totals a client needs to paginate."""

    items: list[ContactRead] = Field(description="Contacts on this page, ordered by the requested sort.")
    total: int = Field(
        description="Total contacts matching the query, ignoring `limit` and `offset`.",
        examples=[42],
    )
    limit: int = Field(description="Page size that was applied.", examples=[50])
    offset: int = Field(description="Number of records skipped.", examples=[0])


class HealthResponse(BaseModel):
    """Result of the liveness probe."""

    status: str = Field(description="Always `ok` when the service can serve traffic.", examples=["ok"])
    database: str = Field(description="Active SQLAlchemy dialect.", examples=["sqlite"])
    contacts: int = Field(description="Number of contacts currently stored.", examples=[3])


class RootResponse(BaseModel):
    """Discovery document listing the API's entry points."""

    name: str = Field(description="Human-readable service name.", examples=["Contacts API"])
    version: str = Field(description="Service version.", examples=["0.1.0"])
    docs: str = Field(description="Path to the Swagger UI.", examples=["/docs"])
    redoc: str = Field(description="Path to the ReDoc UI.", examples=["/redoc"])
    openapi: str = Field(description="Path to the OpenAPI 3.1 document.", examples=["/openapi.json"])
    contacts: str = Field(description="Base path of the contacts collection.", examples=["/api/v1/contacts"])
    health: str = Field(description="Path to the liveness probe.", examples=["/health"])


class ErrorResponse(BaseModel):
    """Shape of every non-validation error returned by the API."""

    detail: str = Field(
        description="Human-readable explanation of the failure.",
        examples=["Contact 42 not found"],
    )
