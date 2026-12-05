"""Store operative accommodation intervals independently of bookings."""
from alembic import op
import sqlalchemy as sa

revision = '20261202_01'
down_revision = '20261125_01'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('athlete', sa.Column('operative_stay_segments', sa.JSON(none_as_null=True)))


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM athlete WHERE operative_stay_segments IS NOT NULL) THEN
            RAISE EXCEPTION 'Operative Aufenthaltsabschnitte sind gespeichert.';
        END IF;
    END $$""")
    op.drop_column('athlete', 'operative_stay_segments')
