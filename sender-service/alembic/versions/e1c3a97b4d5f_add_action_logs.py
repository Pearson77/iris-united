
from typing import Sequence, Union

revision: str = "e1c3a97b4d5f"
down_revision: Union[str, Sequence[str], None] = ("9f1c1d0e6a12", "9f4e5c1d2b7a")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
