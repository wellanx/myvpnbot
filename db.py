"""база. обычный sqlite без всяких orm, через aiosqlite чтоб бот не вис"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT,
    created_at INTEGER NOT NULL,
    trial_used INTEGER NOT NULL DEFAULT 0,
    panel_chat_id INTEGER,
    panel_message_id INTEGER
);

CREATE TABLE IF NOT EXISTS keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    email TEXT NOT NULL,
    client_uuid TEXT NOT NULL,
    inbound_id INTEGER NOT NULL,
    plan_id TEXT NOT NULL,
    link TEXT NOT NULL,
    total_gb INTEGER NOT NULL DEFAULT 0,
    expires_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    reminder_sent INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    plan_id TEXT NOT NULL,
    target_key_id INTEGER,  -- NULL = новый ключ, иначе id ключа для продления
    status TEXT NOT NULL DEFAULT 'pending',  -- pending / paid / cancelled
    created_at INTEGER NOT NULL
);
"""

# старые базы могут быть без этих колонок, докидываем
# try/except ниже нужен потому что при втором запуске они уже есть
MIGRATIONS = [
    "ALTER TABLE keys ADD COLUMN total_gb INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE keys ADD COLUMN reminder_sent INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE orders ADD COLUMN target_key_id INTEGER",
    "ALTER TABLE users ADD COLUMN panel_chat_id INTEGER",
    "ALTER TABLE users ADD COLUMN panel_message_id INTEGER",
]


@dataclass
class KeyRecord:
    id: int
    tg_id: int
    email: str
    client_uuid: str
    inbound_id: int
    plan_id: str
    link: str
    total_gb: int
    expires_at: int
    created_at: int
    active: int
    reminder_sent: int


KEY_COLUMNS = (
    "id, tg_id, email, client_uuid, inbound_id, plan_id, link, "
    "total_gb, expires_at, created_at, active, reminder_sent"
)


class Database:
    def __init__(self, path: str):
        self.path = path
        self._conn: Optional[aiosqlite.Connection] = None

    async def connect(self):
        self._conn = await aiosqlite.connect(self.path)
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()
        for stmt in MIGRATIONS:
            try:
                await self._conn.execute(stmt)
                await self._conn.commit()
            except Exception:
                # значит колонка уже была, ну и ладно
                pass
        await self._migrate_drop_email_unique()

    async def _migrate_drop_email_unique(self):
        """если остался старый UNIQUE на email, пересобираем таблицу без него.
        данные при этом остаются, это нужно для повторных ключей после revoke"""
        cur = await self._conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='keys'"
        )
        row = await cur.fetchone()
        if row and row[0] and "UNIQUE" in row[0]:
            await self._conn.executescript(
                """
                CREATE TABLE keys_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tg_id INTEGER NOT NULL,
                    email TEXT NOT NULL,
                    client_uuid TEXT NOT NULL,
                    inbound_id INTEGER NOT NULL,
                    plan_id TEXT NOT NULL,
                    link TEXT NOT NULL,
                    total_gb INTEGER NOT NULL DEFAULT 0,
                    expires_at INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    reminder_sent INTEGER NOT NULL DEFAULT 0
                );
                INSERT INTO keys_new SELECT * FROM keys;
                DROP TABLE keys;
                ALTER TABLE keys_new RENAME TO keys;
                """
            )
            await self._conn.commit()

    async def close(self):
        if self._conn:
            await self._conn.close()

    # юзеры

    async def ensure_user(self, tg_id: int, username: str | None):
        await self._conn.execute(
            "INSERT INTO users (tg_id, username, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(tg_id) DO UPDATE SET username=excluded.username",
            (tg_id, username, int(time.time())),
        )
        await self._conn.commit()

    async def has_used_trial(self, tg_id: int) -> bool:
        cur = await self._conn.execute("SELECT trial_used FROM users WHERE tg_id=?", (tg_id,))
        row = await cur.fetchone()
        return bool(row and row[0])

    async def mark_trial_used(self, tg_id: int):
        await self._conn.execute("UPDATE users SET trial_used=1 WHERE tg_id=?", (tg_id,))
        await self._conn.commit()

    async def get_panel_message(self, tg_id: int) -> Optional[tuple[int, int]]:
        """последнее сообщение-панель которое бот потом редактирует. если нет то None"""
        cur = await self._conn.execute(
            "SELECT panel_chat_id, panel_message_id FROM users WHERE tg_id=?", (tg_id,)
        )
        row = await cur.fetchone()
        if row and row[0] and row[1]:
            return row[0], row[1]
        return None

    async def set_panel_message(self, tg_id: int, chat_id: int, message_id: int):
        """запоминаем панельное сообщение. строку юзера если надо тоже создаст"""
        await self._conn.execute(
            "INSERT INTO users (tg_id, created_at, panel_chat_id, panel_message_id) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(tg_id) DO UPDATE SET "
            "panel_chat_id=excluded.panel_chat_id, panel_message_id=excluded.panel_message_id",
            (tg_id, int(time.time()), chat_id, message_id),
        )
        await self._conn.commit()

    # ключи

    async def add_key(
        self,
        tg_id: int,
        email: str,
        client_uuid: str,
        inbound_id: int,
        plan_id: str,
        link: str,
        total_gb: int,
        expires_at: int,
    ) -> int:
        cur = await self._conn.execute(
            "INSERT INTO keys (tg_id, email, client_uuid, inbound_id, plan_id, link, total_gb, expires_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (tg_id, email, client_uuid, inbound_id, plan_id, link, total_gb, expires_at, int(time.time())),
        )
        await self._conn.commit()
        return cur.lastrowid

    async def get_user_keys(self, tg_id: int) -> list[KeyRecord]:
        cur = await self._conn.execute(
            f"SELECT {KEY_COLUMNS} FROM keys WHERE tg_id=? ORDER BY id DESC",
            (tg_id,),
        )
        rows = await cur.fetchall()
        return [KeyRecord(*row) for row in rows]

    async def get_expired_keys_for_user(self, tg_id: int) -> list[KeyRecord]:
        cur = await self._conn.execute(
            f"SELECT {KEY_COLUMNS} FROM keys WHERE tg_id=? AND active=1 AND expires_at!=0 AND expires_at <= ? ORDER BY id DESC",
            (tg_id, int(time.time())),
        )
        rows = await cur.fetchall()
        return [KeyRecord(*row) for row in rows]

    async def get_active_keys(self) -> list[KeyRecord]:
        cur = await self._conn.execute(f"SELECT {KEY_COLUMNS} FROM keys WHERE active=1")
        rows = await cur.fetchall()
        return [KeyRecord(*row) for row in rows]

    async def get_active_key(self, tg_id: int) -> Optional[KeyRecord]:
        """самый свежий активный ключ, например для /addtime"""
        cur = await self._conn.execute(
            f"SELECT {KEY_COLUMNS} FROM keys WHERE tg_id=? AND active=1 ORDER BY id DESC LIMIT 1",
            (tg_id,),
        )
        row = await cur.fetchone()
        return KeyRecord(*row) if row else None

    async def get_active_key_by_email(self, email: str) -> Optional[KeyRecord]:
        cur = await self._conn.execute(
            f"SELECT {KEY_COLUMNS} FROM keys WHERE email=? AND active=1 ORDER BY id DESC LIMIT 1",
            (email,),
        )
        row = await cur.fetchone()
        return KeyRecord(*row) if row else None

    async def get_active_keys_for_user(self, tg_id: int) -> list[KeyRecord]:
        """все живые ключи юзера, их тут может быть несколько"""
        cur = await self._conn.execute(
            f"SELECT {KEY_COLUMNS} FROM keys WHERE tg_id=? AND active=1 ORDER BY id DESC",
            (tg_id,),
        )
        rows = await cur.fetchall()
        return [KeyRecord(*row) for row in rows]

    async def get_key_by_id(self, key_id: int) -> Optional[KeyRecord]:
        cur = await self._conn.execute(f"SELECT {KEY_COLUMNS} FROM keys WHERE id=?", (key_id,))
        row = await cur.fetchone()
        return KeyRecord(*row) if row else None

    async def deactivate_key(self, key_id: int):
        await self._conn.execute("UPDATE keys SET active=0 WHERE id=?", (key_id,))
        await self._conn.commit()

    async def renew_key(self, key_id: int, plan_id: str, total_gb: int, expires_at: int):
        """продлеваем ключ и заодно сбрасываем напоминалку"""
        await self._conn.execute(
            "UPDATE keys SET plan_id=?, total_gb=?, expires_at=?, active=1, reminder_sent=0 WHERE id=?",
            (plan_id, total_gb, expires_at, key_id),
        )
        await self._conn.commit()

    async def extend_key(self, key_id: int, expires_at: int, total_gb: Optional[int] = None):
        """админское продление, тариф не трогаем"""
        if total_gb is not None:
            await self._conn.execute(
                "UPDATE keys SET expires_at=?, total_gb=?, active=1, reminder_sent=0 WHERE id=?",
                (expires_at, total_gb, key_id),
            )
        else:
            await self._conn.execute(
                "UPDATE keys SET expires_at=?, active=1, reminder_sent=0 WHERE id=?",
                (expires_at, key_id),
            )
        await self._conn.commit()

    async def mark_reminder_sent(self, key_id: int):
        await self._conn.execute("UPDATE keys SET reminder_sent=1 WHERE id=?", (key_id,))
        await self._conn.commit()

    # заказы с ручной оплатой

    async def create_order(self, tg_id: int, plan_id: str, target_key_id: Optional[int] = None) -> int:
        """target_key_id нет = новый ключ, есть = продлеваем этот ключ"""
        cur = await self._conn.execute(
            "INSERT INTO orders (tg_id, plan_id, target_key_id, created_at) VALUES (?, ?, ?, ?)",
            (tg_id, plan_id, target_key_id, int(time.time())),
        )
        await self._conn.commit()
        return cur.lastrowid

    async def get_order(self, order_id: int) -> Optional[tuple]:
        cur = await self._conn.execute(
            "SELECT id, tg_id, plan_id, status, target_key_id FROM orders WHERE id=?", (order_id,)
        )
        return await cur.fetchone()

    async def get_pending_orders(self) -> list[tuple]:
        cur = await self._conn.execute(
            "SELECT id, tg_id, plan_id, target_key_id FROM orders WHERE status='pending' ORDER BY created_at DESC"
        )
        rows = await cur.fetchall()
        return rows

    async def set_order_status(self, order_id: int, status: str):
        await self._conn.execute("UPDATE orders SET status=? WHERE id=?", (status, order_id))
        await self._conn.commit()
