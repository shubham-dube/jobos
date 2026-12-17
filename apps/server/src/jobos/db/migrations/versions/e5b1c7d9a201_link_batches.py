"""link batches and items (spec 0003: apply to any job link)

Revision ID: e5b1c7d9a201
Revises: d4a8b0c2e913
Create Date: 2026-12-03 12:00:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'e5b1c7d9a201'
down_revision: str | None = 'd4a8b0c2e913'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        'link_batches',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('candidate_id', sa.Uuid(), nullable=False),
        sa.Column('raw_text_hash', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('options', JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('workflow_id', sa.String(length=200), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['candidate_id'], ['candidates.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_link_batches_candidate_id'), 'link_batches', ['candidate_id'], unique=False)
    op.create_table(
        'link_items',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('batch_id', sa.Uuid(), nullable=False),
        sa.Column('candidate_id', sa.Uuid(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('raw_url', sa.Text(), nullable=False),
        sa.Column('canonical_url', sa.Text(), nullable=False),
        sa.Column('link_type', sa.String(length=30), nullable=False, server_default='unknown'),
        sa.Column('tags', JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('state', sa.String(length=20), nullable=False, server_default='new'),
        sa.Column('reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('apply_url', sa.Text(), nullable=False, server_default=''),
        sa.Column('apply_family', sa.String(length=30), nullable=False, server_default=''),
        sa.Column('job_id', sa.Uuid(), nullable=True),
        sa.Column('application_id', sa.Uuid(), nullable=True),
        sa.Column('duplicate_of', sa.Uuid(), nullable=True),
        sa.Column('resolved', JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['batch_id'], ['link_batches.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['candidate_id'], ['candidates.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['application_id'], ['applications.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_link_items_batch_id'), 'link_items', ['batch_id'], unique=False)
    op.create_index(op.f('ix_link_items_state'), 'link_items', ['state'], unique=False)
    op.create_index('ix_link_items_candidate_canonical', 'link_items', ['candidate_id', 'canonical_url'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_link_items_candidate_canonical', table_name='link_items')
    op.drop_index(op.f('ix_link_items_state'), table_name='link_items')
    op.drop_index(op.f('ix_link_items_batch_id'), table_name='link_items')
    op.drop_table('link_items')
    op.drop_index(op.f('ix_link_batches_candidate_id'), table_name='link_batches')
    op.drop_table('link_batches')
