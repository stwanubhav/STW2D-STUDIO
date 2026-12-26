"""SQLite database tables for AI usage tracking and notifications."""
import sqlalchemy as sa

from . import config

DB_PATH = config.DATA_DIR / "studio.db"
engine = sa.create_engine(f"sqlite:///{DB_PATH}", future=True, connect_args={"check_same_thread": False})
meta = sa.MetaData()

usage = sa.Table(
    "usage",
    meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("user_id", sa.String(64), index=True, nullable=False),
    sa.Column("t", sa.Float, index=True, nullable=False),
    sa.Column("tokens_in", sa.Integer, nullable=False, default=0),
    sa.Column("tokens_out", sa.Integer, nullable=False, default=0),
    sa.Column("purpose", sa.String(80), nullable=False, default=""),
    sa.Column("creator", sa.String(80), nullable=True),
    sa.Column("place", sa.String(200), nullable=True),
)

notices = sa.Table(
    "notices",
    meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("user_id", sa.String(64), index=True, nullable=False),
    sa.Column("t", sa.Float, nullable=False),
    sa.Column("kind", sa.String(32), nullable=False, default="info"),
    sa.Column("title", sa.String(200), nullable=False),
    sa.Column("body", sa.Text, nullable=False, default=""),
    sa.Column("link", sa.String(300), nullable=False, default=""),
    sa.Column("read", sa.Boolean, nullable=False, default=False),
)

meta.create_all(engine)
