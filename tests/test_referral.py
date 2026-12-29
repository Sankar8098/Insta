"""Referral rules (crud.set_referrer / count_referrals) on a throwaway SQLite DB."""
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from database import crud
from database.models import Base


def _run(coro):
    return asyncio.run(coro)


async def _scenario(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'r.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    make = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with make() as s:
        for uid in (1, 2, 3, 4):
            await crud.get_or_create_user(s, uid)
        await crud.get_or_create_user(s, 99, is_bot=True)
        old = await crud.get_user(s, 4)
        old.onboarded = 1                        # already uses the bot
        await s.commit()

        results = {
            "new user": await crud.set_referrer(s, 2, 1),
            "second time": await crud.set_referrer(s, 2, 3),      # already credited
            "self": await crud.set_referrer(s, 3, 3),
            "unknown referrer": await crud.set_referrer(s, 3, 12345),
            "bot referrer": await crud.set_referrer(s, 3, 99),
            "old user": await crud.set_referrer(s, 4, 1),
            "another new": await crud.set_referrer(s, 3, 1),
        }
        count = await crud.count_referrals(s, 1)
        referrer_of_2 = (await crud.get_user(s, 2)).referred_by
    await engine.dispose()
    return results, count, referrer_of_2


def test_referral_rules(tmp_path):
    results, count, referrer_of_2 = _run(_scenario(tmp_path))
    assert results == {
        "new user": True, "second time": False, "self": False,
        "unknown referrer": False, "bot referrer": False, "old user": False,
        "another new": True,
    }
    assert count == 2
    assert referrer_of_2 == 1
