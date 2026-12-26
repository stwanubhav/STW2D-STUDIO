"""Record AI calls and token usage per workspace and purpose."""
import threading
import time
from collections import defaultdict

import sqlalchemy as sa

from . import ai, ctx, db

_where = threading.local()
_brief: dict = {}


def set_context(workspace: str = None, where: str = None):
    _where.workspace, _where.where = workspace, where


def record(tokens_in: int, tokens_out: int, purpose: str):
    uid = ctx.uid()
    with db.engine.begin() as c:
        c.execute(
            db.usage.insert().values(
                user_id=uid,
                t=time.time(),
                tokens_in=max(0, int(tokens_in)),
                tokens_out=max(0, int(tokens_out)),
                purpose=purpose[:60],
                creator=getattr(_where, "workspace", None),
                place=(getattr(_where, "where", None) or "")[:200],
            )
        )
    _brief.pop(uid, None)
    ctx.bump(uid)


def _day(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _tokens():
    return db.usage.c.tokens_in + db.usage.c.tokens_out


def brief() -> dict:
    uid, now = ctx.uid(), time.time()
    got = _brief.get(uid)
    if got and now - got[0] < 10:
        return dict(got[1])
    midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    u = db.usage.c
    with db.engine.connect() as c:
        today = c.execute(sa.select(sa.func.count(), sa.func.coalesce(sa.func.sum(_tokens()), 0)).where(u.user_id == uid, u.t >= midnight)).first()
    out = {
        "ready": ai.ready(),
        "provider": ai.label(),
        "model": (ai.models() or [""])[0],
        "today_calls": int(today[0]),
        "today_tokens": int(today[1]),
        "problem": ai.problem["text"] if ai.problem["text"] and now - ai.problem["at"] < 6 * 3600 else "",
    }
    _brief[uid] = (now, out)
    return dict(out)


def summary(workspace_names: dict) -> dict:
    uid, now = ctx.uid(), time.time()
    u = db.usage.c
    with db.engine.connect() as c:
        totals = c.execute(sa.select(sa.func.count(), sa.func.coalesce(sa.func.sum(_tokens()), 0)).where(u.user_id == uid)).first()
        by_purpose = [
            [r[0], int(r[1] or 0), r[2]]
            for r in c.execute(sa.select(u.purpose, sa.func.sum(_tokens()), sa.func.count()).where(u.user_id == uid).group_by(u.purpose).order_by(sa.func.sum(_tokens()).desc()))
        ]
        by_ws = defaultdict(lambda: [0, 0])
        for r in c.execute(sa.select(u.creator, sa.func.sum(_tokens()), sa.func.count()).where(u.user_id == uid).group_by(u.creator)):
            key = workspace_names.get(r[0], "General") if r[0] else "General"
            by_ws[key][0] += int(r[1] or 0)
            by_ws[key][1] += r[2]
        days = [_day(now - 86400 * i) for i in range(29, -1, -1)]
        daily = {d: [0, 0] for d in days}
        for r in c.execute(sa.select(u.t, u.tokens_in, u.tokens_out).where(u.user_id == uid, u.t >= now - 31 * 86400)):
            d = _day(r[0])
            if d in daily:
                daily[d][0] += int(r[1]) + int(r[2])
                daily[d][1] += 1
        recent = [
            {
                "t": float(r["t"]),
                "tokens": int(r["tokens_in"]) + int(r["tokens_out"]),
                "purpose": str(r["purpose"] or ""),
                "where": str(r["place"] or ""),
                "workspace_name": workspace_names.get(r["creator"], "") if r["creator"] else "",
            }
            for r in c.execute(sa.select(db.usage).where(u.user_id == uid).order_by(u.t.desc()).limit(60)).mappings()
        ]
    return {
        **brief(),
        "calls_total": int(totals[0]),
        "tokens_total": int(totals[1]),
        "daily": [{"day": d, "tokens": daily[d][0], "calls": daily[d][1]} for d in days],
        "by_purpose": by_purpose,
        "by_workspace": sorted(([k, v[0], v[1]] for k, v in by_ws.items()), key=lambda x: -x[1]),
        "recent": recent,
    }
