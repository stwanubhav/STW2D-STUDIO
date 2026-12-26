"""In-app notification bell persistence."""
import time

import sqlalchemy as sa

from . import ctx, db


def add(uid: str, kind: str, title: str, body: str = "", link: str = ""):
    with db.engine.begin() as c:
        c.execute(
            db.notices.insert().values(
                user_id=uid, t=time.time(), kind=kind[:32], title=title[:200], body=body[:2000], link=link[:300], read=False
            )
        )
    ctx.bump(uid)


def unread() -> int:
    n = db.notices.c
    with db.engine.connect() as c:
        return int(c.execute(sa.select(sa.func.count()).where(n.user_id == ctx.uid(), n.read == False)).scalar() or 0)


def list_recent(limit: int = 30) -> list[dict]:
    n = db.notices.c
    with db.engine.connect() as c:
        rows = c.execute(sa.select(db.notices).where(n.user_id == ctx.uid()).order_by(n.t.desc()).limit(limit)).mappings()
        return [dict(r) for r in rows]


def mark_all_read():
    n = db.notices.c
    with db.engine.begin() as c:
        c.execute(db.notices.update().where(n.user_id == ctx.uid(), n.read == False).values(read=True))
    ctx.bump()
