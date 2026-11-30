"""Add analysis.score_details

Revision ID: b4e8c1a6d2f7
Revises: a9d2e4b7c1f3
Create Date: 2026-11-25 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b4e8c1a6d2f7"
down_revision: Union[str, None] = "a9d2e4b7c1f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade():
    op.add_column("analysis", sa.Column("score_details", postgresql.JSONB(), nullable=True))


def downgrade():
    op.drop_column("analysis", "score_details")
