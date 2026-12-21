"""Merge orphaned migration heads.

Fixes "Multiple head revisions are present for given argument 'head'" --
alembic upgrade head failed outright on any database that had never been
hand-stamped past this point, because the migration history had three
disconnected heads that were never reconciled when their respective
branches were merged into main:

  - a0de76065ee4 (adds app_config.chaos_system_enabled) -- a standalone
    branch off 5fc4b1ca348f (initial) via 5a74b2c2453b/bb2966c11979/
    10dfb93bc8bc, included in the initial repo-reorg commit but never
    connected to the chain actually used going forward.
  - 4569c8b1cbd0 (adds app_config.diagnostic_mcp_servers) -- same story,
    branches directly off 7998f6833b63 instead of continuing to
    60c806a430f6 like the rest of that chain did.
  - d2f6a8b1c4e7 (most recent, actively-developed chain) -- the one real
    "main line" head before this merge.

Both orphaned columns (chaos_system_enabled, diagnostic_mcp_servers) are
live, actively-used app_config columns (see
src/server/models/db/app_config.py) -- not dead code to drop. 3939584b27df
(on the d2f6a8b1c4e7 side) already alters chaos_system_enabled assuming it
exists, so a0de76065ee4 was given an explicit `depends_on` there to force
correct ordering on a from-scratch upgrade; see that revision's own
docstring. This revision is a pure join point -- no schema changes of its
own.

Revision ID: 6aca1dea6791
Revises: a0de76065ee4, 4569c8b1cbd0, d2f6a8b1c4e7
Create Date: 2026-12-18 00:00:00.000000
"""
from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "6aca1dea6791"
down_revision: Union[str, Sequence[str], None] = (
    "a0de76065ee4",
    "4569c8b1cbd0",
    "d2f6a8b1c4e7",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
