from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.api.routers.internal import MessengerIdentityIn
from src.services.messenger_identity import max_profile_identity


def _profile(
    *,
    max_user_id=95852682,
    account_user_id=95852682,
    display_name="Ангелина",
    username="",
    first_name="Дарья",
):
    return SimpleNamespace(
        max_user_id=max_user_id,
        first_name=first_name,
        full_name=f"{first_name} Иванова" if first_name else "",
        messenger_accounts=[
            SimpleNamespace(
                channel="max",
                user_id=account_user_id,
                display_name=display_name,
                username=username,
            )
        ],
    )


def test_max_profile_identity_prefers_current_messenger_name():
    assert max_profile_identity(_profile()) == (95852682, "Ангелина")
    assert max_profile_identity(_profile(display_name="", username="daria")) == (
        95852682,
        "daria",
    )


def test_max_profile_identity_falls_back_for_existing_binding():
    assert max_profile_identity(_profile(account_user_id=111)) == (95852682, "Дарья")
    assert max_profile_identity(_profile(display_name="   ")) == (95852682, "Дарья")
    assert max_profile_identity(_profile(max_user_id=None)) is None


@pytest.mark.parametrize("user_id", [True, 0, -1, 2**63])
def test_messenger_identity_rejects_invalid_user_ids(user_id):
    with pytest.raises(ValidationError):
        MessengerIdentityIn(user_id=user_id)
