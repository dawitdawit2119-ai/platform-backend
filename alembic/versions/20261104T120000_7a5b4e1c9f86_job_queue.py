"""PostgreSQL job queue for self-hosting (QUEUE_BACKEND=postgres)

Revision ID: 7a5b4e1c9f86
Revises: 6f4a3d0b8e75
Create Date: 2026-11-04 12:00:00

Replaces SQS + EventBridge when the backend runs on its own server: publishers insert rows,
`python -m src.worker` claims them with FOR UPDATE SKIP LOCKED and `python -m src.scheduler`
enqueues the periodic jobs (dedupe_key keeps each schedule slot unique).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '7a5b4e1c9f86'
down_revision: Union[str, Sequence[str], None] = '6f4a3d0b8e75'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'job_queue',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column('job_type', sa.String(length=100), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"),
                  nullable=False),
        sa.Column('status', sa.String(length=20), server_default='queued', nullable=False),
        sa.Column('attempts', sa.SmallInteger(), server_default='0', nullable=False),
        sa.Column('max_attempts', sa.SmallInteger(), server_default='5', nullable=False),
        sa.Column('run_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('locked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('locked_by', sa.String(length=200), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('dedupe_key', sa.String(length=200), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('dedupe_key'),
    )
    op.create_index('ix_job_queue_claim', 'job_queue', ['status', 'run_at'], unique=False)
    op.create_index('ix_job_queue_type_status', 'job_queue', ['job_type', 'status'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_job_queue_type_status', table_name='job_queue')
    op.drop_index('ix_job_queue_claim', table_name='job_queue')
    op.drop_table('job_queue')
