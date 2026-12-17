import pytest
from pydantic import ValidationError

from src.api.routers.profiles import ContactInput, _contact_pairs
from src.api.serialization import serialize_profile
from src.db.models import (
    CONTACT_TYPE_EMAIL,
    CONTACT_TYPE_PHONE,
    CONTACT_TYPE_TELEGRAM,
    CONTACT_TYPE_VK,
)
from src.repositories.profile_repository import ProfileRepository


def test_contact_input_rejects_unknown_type():
    with pytest.raises(ValidationError):
        ContactInput(type="fax", value="123")


def test_contact_input_requires_non_empty_value():
    with pytest.raises(ValidationError):
        ContactInput(type=CONTACT_TYPE_EMAIL, value="   ")


def test_contact_input_trims_value():
    assert ContactInput(type=CONTACT_TYPE_PHONE, value="  +7 900  ").value == "+7 900"
    assert _contact_pairs([ContactInput(type=CONTACT_TYPE_EMAIL, value="a@b.c")]) == [
        (CONTACT_TYPE_EMAIL, "a@b.c")
    ]


@pytest.mark.parametrize(
    ("contact_type", "value"),
    [
        (CONTACT_TYPE_TELEGRAM, "javascript:alert(1)"),
        (CONTACT_TYPE_TELEGRAM, "https://evil.example/user"),
        (CONTACT_TYPE_TELEGRAM, "https://user:pass@t.me/name"),
        (CONTACT_TYPE_VK, "http://vk.com/name"),
        (CONTACT_TYPE_VK, "https://vk.com/"),
    ],
)
def test_social_contact_rejects_unsafe_url(contact_type, value):
    with pytest.raises(ValidationError):
        ContactInput(type=contact_type, value=value)


def test_social_contact_accepts_approved_https_profiles():
    assert ContactInput(
        type=CONTACT_TYPE_TELEGRAM, value=" https://t.me/daria "
    ).value == "https://t.me/daria"
    assert ContactInput(
        type=CONTACT_TYPE_VK, value="https://vk.com/daria"
    ).value == "https://vk.com/daria"


@pytest.mark.asyncio
async def test_set_contacts_replaces_and_serializes(db_session, personal_fields_visible):
    profiles = ProfileRepository(db_session)
    profile = await profiles.create(full_name="Иван Петров")
    await profiles.set_contacts(
        profile,
        [
            (CONTACT_TYPE_EMAIL, "ivan@example.com"),
            (CONTACT_TYPE_PHONE, "+7 900 111-22-33"),
        ],
    )
    await db_session.commit()

    fresh = await profiles.get_by_id(profile.id)
    serialized = serialize_profile(fresh)
    contacts = serialized["contacts"]
    assert {(c["type"], c["value"]) for c in contacts} == {
        (CONTACT_TYPE_EMAIL, "ivan@example.com"),
        (CONTACT_TYPE_PHONE, "+7 900 111-22-33"),
    }
    assert all("id" in c for c in contacts)

    await profiles.set_contacts(fresh, [(CONTACT_TYPE_EMAIL, "new@example.com")])
    await db_session.commit()
    fresh2 = await profiles.get_by_id(profile.id)
    contacts2 = serialize_profile(fresh2)["contacts"]
    assert [(c["type"], c["value"]) for c in contacts2] == [
        (CONTACT_TYPE_EMAIL, "new@example.com")
    ]


@pytest.mark.asyncio
async def test_set_contacts_empty_clears(db_session):
    profiles = ProfileRepository(db_session)
    profile = await profiles.create(full_name="Пустой Контакт")
    await profiles.set_contacts(profile, [(CONTACT_TYPE_PHONE, "+7 000")])
    await db_session.commit()
    await profiles.set_contacts(await profiles.get_by_id(profile.id), [])
    await db_session.commit()
    fresh = await profiles.get_by_id(profile.id)
    assert serialize_profile(fresh)["contacts"] == []
