from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


class Database:
    def __init__(self, s):
        self.engine = create_async_engine(
            s.database_url,
            hide_parameters=True,
            pool_pre_ping=True,
            pool_size=s.database_pool_size,
            pool_timeout=3,
            connect_args={'timeout': 4, 'command_timeout': 15},
        )
        self.sessions = async_sessionmaker(self.engine)

    @asynccontextmanager
    async def transaction(self):
        async with self.sessions.begin() as session:
            yield Queries(session)

    async def rows(self, sql, **params):
        async with self.transaction() as q:
            return await q.rows(sql, **params)


class Queries:
    def __init__(self, session):
        self.session = session

    async def rows(self, sql, **params):
        result = await self.session.execute(text(sql), params)
        return [dict(row) for row in result.mappings()] if result.returns_rows else []
