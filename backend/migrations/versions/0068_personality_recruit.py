"""四色性格测试（招聘版）并入喜又人力：岗位 / 提交 / 飞书 outbox（2027-01-02）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0068_personality_recruit"
down_revision = "0067_attendance_rest_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "personality_position",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("code", name="uq_personality_position_code"),
    )
    op.create_index("ix_personality_position_code", "personality_position", ["code"])

    op.create_table(
        "personality_submission",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("position_code", sa.String(length=32), nullable=False),
        sa.Column("position_name", sa.String(length=60), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("phone", sa.String(length=11), nullable=False),
        sa.Column("d", sa.Integer(), nullable=False),
        sa.Column("i", sa.Integer(), nullable=False),
        sa.Column("s", sa.Integer(), nullable=False),
        sa.Column("c", sa.Integer(), nullable=False),
        sa.Column("dominant", sa.String(length=16), nullable=False),
        sa.Column("answers", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_personality_submission_position_code", "personality_submission", ["position_code"]
    )

    op.create_table(
        "personality_outbox",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.String(length=40), nullable=False),
        sa.Column("submission_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(length=200), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("event_id", name="uq_personality_outbox_event_id"),
    )
    op.create_index("ix_personality_outbox_event_id", "personality_outbox", ["event_id"])
    op.create_index(
        "ix_personality_outbox_submission_id", "personality_outbox", ["submission_id"]
    )


def downgrade() -> None:
    op.drop_table("personality_outbox")
    op.drop_table("personality_submission")
    op.drop_table("personality_position")
