"""Persistent Study Sessions, coach evidence and rating correction audit."""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from alembic import op

revision = 'lan35_0014'
down_revision = 'lan34_0013'
branch_labels = None
depends_on = None


def base():
    return [sa.Column('id', sa.Uuid(), primary_key=True),
            sa.Column('collection_id', sa.Uuid(), sa.ForeignKey('collections.id', ondelete='CASCADE'), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False)]


def upgrade():
    op.create_table('study_sessions', *base(),
        sa.Column('deck_id', sa.Uuid(), nullable=False),
        sa.Column('scope_key', sa.String(64), nullable=False),
        sa.Column('scope', JSONB(), nullable=False),
        sa.Column('ended_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('collection_id', 'id'),
        sa.ForeignKeyConstraint(['collection_id', 'deck_id'], ['decks.collection_id', 'decks.id'], ondelete='CASCADE'))
    op.create_index('uq_open_study_scope', 'study_sessions', ['collection_id', 'scope_key'], unique=True, postgresql_where=sa.text('ended_at IS NULL'))
    for name, kind, kwargs in [('study_session_id', sa.Uuid(), {}), ('practice_deck_id', sa.Uuid(), {}),
            ('schedule_before', JSONB(), {}), ('scheduling_snapshot', JSONB(), {}),
            ('rating_revision', sa.Integer(), {'nullable': False, 'server_default': '0'})]:
        op.add_column('attempts', sa.Column(name, kind, **kwargs))
    op.create_index('ix_attempts_study_session_id', 'attempts', ['study_session_id'])
    op.create_foreign_key('fk_attempt_study_session', 'attempts', 'study_sessions', ['collection_id', 'study_session_id'], ['collection_id', 'id'])
    op.create_table('coach_messages', *base(),
        sa.Column('session_id', sa.Uuid(), nullable=False), sa.Column('source_key', sa.String(160), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False), sa.Column('text', sa.Text(), nullable=False),
        sa.Column('references', JSONB(), nullable=False), sa.Column('details', JSONB(), nullable=False),
        sa.UniqueConstraint('session_id', 'source_key'),
        sa.ForeignKeyConstraint(['collection_id', 'session_id'], ['study_sessions.collection_id', 'study_sessions.id'], ondelete='CASCADE'))
    op.create_table('coach_executions', *base(),
        sa.Column('session_id', sa.Uuid(), nullable=False), sa.Column('request_key', sa.Uuid(), nullable=False),
        sa.Column('payload_hash', sa.String(64), nullable=False), sa.Column('question', sa.Text(), nullable=False),
        sa.Column('intent', sa.String(16), nullable=False), sa.Column('target_attempt_id', sa.Uuid()),
        sa.Column('snapshot', JSONB(), nullable=False), sa.Column('status', sa.String(16), nullable=False),
        sa.Column('generation', sa.Integer(), nullable=False), sa.Column('lease_until', sa.DateTime(timezone=True)),
        sa.Column('error_code', sa.String(40)), sa.UniqueConstraint('collection_id', 'id'),
        sa.UniqueConstraint('collection_id', 'request_key'),
        sa.CheckConstraint("status IN ('pending','running','succeeded','failed','cancelled')", name='ck_coach_execution_status'),
        sa.ForeignKeyConstraint(['collection_id', 'session_id'], ['study_sessions.collection_id', 'study_sessions.id'], ondelete='CASCADE'))
    op.create_index('uq_active_coach_session', 'coach_executions', ['session_id'], unique=True, postgresql_where=sa.text("status IN ('pending','running')"))
    op.create_table('coach_events', *base(), sa.Column('execution_id', sa.Uuid(), nullable=False),
        sa.Column('sequence', sa.Integer(), nullable=False), sa.Column('kind', sa.String(32), nullable=False),
        sa.Column('data', JSONB(), nullable=False), sa.UniqueConstraint('execution_id', 'sequence'),
        sa.ForeignKeyConstraint(['collection_id', 'execution_id'], ['coach_executions.collection_id', 'coach_executions.id'], ondelete='CASCADE'))
    op.create_table('rating_corrections', *base(), sa.Column('attempt_id', sa.Uuid(), nullable=False),
        sa.Column('before', JSONB(), nullable=False), sa.Column('after', JSONB(), nullable=False),
        sa.ForeignKeyConstraint(['collection_id', 'attempt_id'], ['attempts.collection_id', 'attempts.id'], ondelete='CASCADE'))
    for table in ('study_sessions', 'coach_messages', 'coach_executions', 'coach_events', 'rating_corrections'):
        op.create_index('ix_' + table + '_collection_id', table, ['collection_id'])


def downgrade():
    for table in ('rating_corrections', 'coach_events', 'coach_executions', 'coach_messages'):
        op.drop_table(table)
    op.drop_constraint('fk_attempt_study_session', 'attempts', type_='foreignkey')
    op.drop_index('ix_attempts_study_session_id', table_name='attempts')
    for name in ('rating_revision', 'scheduling_snapshot', 'schedule_before', 'practice_deck_id', 'study_session_id'):
        op.drop_column('attempts', name)
    op.drop_table('study_sessions')
