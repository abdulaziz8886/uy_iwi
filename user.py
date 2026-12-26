import sqlite3
from contextlib import closing
from pathlib import Path


DATABASE_PATH = Path(__file__).with_name("db.sqlite3")


def initialize_db() -> None:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		connection.execute(
			"""
			CREATE TABLE IF NOT EXISTS users (
				telegram_id INTEGER PRIMARY KEY,
				full_name TEXT NOT NULL,
				username TEXT,
				status TEXT NOT NULL DEFAULT 'pending'
					CHECK (status IN ('pending', 'approved', 'rejected')),
				created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
			)
			"""
		)
		connection.execute(
			"""
			CREATE TABLE IF NOT EXISTS homeworks (
				id INTEGER PRIMARY KEY AUTOINCREMENT,
				start_page INTEGER NOT NULL,
				end_page INTEGER NOT NULL,
				deadline TEXT NOT NULL,
				status TEXT NOT NULL DEFAULT 'active'
					CHECK (status IN ('active', 'expired', 'done')),
				created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
				task TEXT NOT NULL DEFAULT ''
			)
			"""
		)
		connection.execute(
			"""
			CREATE TABLE IF NOT EXISTS homework_users (
				homework_id INTEGER NOT NULL,
				telegram_id INTEGER NOT NULL,
				status TEXT NOT NULL DEFAULT 'pending'
					CHECK (status IN ('pending', 'completed', 'missed')),
				completed_at TEXT,
				completed_late INTEGER NOT NULL DEFAULT 0,
				PRIMARY KEY (homework_id, telegram_id)
			)
			"""
		)
		connection.execute(
			"""
			CREATE TABLE IF NOT EXISTS bot_settings (
				key TEXT PRIMARY KEY,
				value TEXT NOT NULL
			)
			"""
		)
		connection.execute(
			"""
			CREATE TABLE IF NOT EXISTS private_homework_messages (
				telegram_id INTEGER NOT NULL,
				message_id INTEGER NOT NULL,
				PRIMARY KEY (telegram_id, message_id)
			)
			"""
		)
		connection.execute(
			"""
			CREATE TABLE IF NOT EXISTS monthly_reports (
				month_key TEXT PRIMARY KEY,
				sent_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
			)
			"""
		)
		user_columns = {
			row[1] for row in connection.execute("PRAGMA table_info(users)")
		}
		if "nickname" not in user_columns:
			connection.execute(
				"ALTER TABLE users ADD COLUMN nickname TEXT NOT NULL DEFAULT ''"
			)
		homework_columns = {
			row[1] for row in connection.execute("PRAGMA table_info(homeworks)")
		}
		homework_user_columns = {
			row[1] for row in connection.execute("PRAGMA table_info(homework_users)")
		}
		if "completed_late" not in homework_user_columns:
			connection.execute(
				"ALTER TABLE homework_users ADD COLUMN completed_late INTEGER NOT NULL DEFAULT 0"
			)
		if "task" not in homework_columns:
			connection.execute(
				"ALTER TABLE homeworks ADD COLUMN task TEXT NOT NULL DEFAULT ''"
			)
		homework_schema = connection.execute(
			"SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'homeworks'"
		).fetchone()[0]
		if "'done'" not in homework_schema:
			connection.execute("ALTER TABLE homeworks RENAME TO homeworks_old")
			connection.execute(
				"""CREATE TABLE homeworks (
					id INTEGER PRIMARY KEY AUTOINCREMENT,
					start_page INTEGER NOT NULL,
					end_page INTEGER NOT NULL,
					deadline TEXT NOT NULL,
					status TEXT NOT NULL DEFAULT 'active'
						CHECK (status IN ('active', 'expired', 'done')),
					created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
					task TEXT NOT NULL DEFAULT ''
				)"""
			)
			connection.execute(
				"""INSERT INTO homeworks
				   (id, start_page, end_page, deadline, status, created_at, task)
				   SELECT id, start_page, end_page, deadline, status, created_at, task
				   FROM homeworks_old"""
			)
			connection.execute("DROP TABLE homeworks_old")
		connection.commit()


def set_group_chat_id(chat_id: int) -> None:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			connection.execute(
				"""INSERT INTO bot_settings (key, value) VALUES ('group_chat_id', ?)
				   ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
				(str(chat_id),),
			)


def get_group_chat_id() -> int | None:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		row = connection.execute(
			"SELECT value FROM bot_settings WHERE key = 'group_chat_id'"
		).fetchone()
		return int(row[0]) if row else None


def register_user(
	telegram_id: int, full_name: str, username: str | None
) -> tuple[str, bool]:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			row = connection.execute(
				"SELECT status FROM users WHERE telegram_id = ?", (telegram_id,)
			).fetchone()

			if row is None:
				connection.execute(
					"""INSERT INTO users (telegram_id, full_name, username)
					   VALUES (?, ?, ?)""",
					(telegram_id, full_name, username),
				)
				return "pending", True

			connection.execute(
				"""UPDATE users SET full_name = ?, username = ?
				   WHERE telegram_id = ?""",
				(full_name, username, telegram_id),
			)
			return row[0], False


def set_user_status(
	telegram_id: int, status: str, nickname: str | None = None
) -> bool:
	if status not in {"approved", "rejected"}:
		raise ValueError("Noto'g'ri foydalanuvchi holati")
	if status == "approved" and not (nickname and nickname.strip()):
		return False

	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			if status == "approved":
				cursor = connection.execute(
					"""UPDATE users SET status = ?, nickname = ?
					   WHERE telegram_id = ? AND status = 'pending'""",
					(status, nickname.strip(), telegram_id),
				)
			else:
				cursor = connection.execute(
					"""UPDATE users SET status = ?
					   WHERE telegram_id = ? AND status = 'pending'""",
					(status, telegram_id),
				)
			return cursor.rowcount > 0


def get_student_nickname(telegram_id: int) -> str | None:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		row = connection.execute(
			"""SELECT COALESCE(NULLIF(nickname, ''), full_name)
			   FROM users WHERE telegram_id = ?""",
			(telegram_id,),
		).fetchone()
		return row[0] if row else None


def get_private_homework_message_ids(telegram_id: int) -> list[int]:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		rows = connection.execute(
			"SELECT message_id FROM private_homework_messages WHERE telegram_id = ?",
			(telegram_id,),
		).fetchall()
		return [row[0] for row in rows]


def clear_private_homework_message_ids(telegram_id: int) -> None:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			connection.execute(
				"DELETE FROM private_homework_messages WHERE telegram_id = ?",
				(telegram_id,),
			)


def save_private_homework_message_ids(telegram_id: int, message_ids: list[int]) -> None:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			connection.executemany(
				"INSERT OR IGNORE INTO private_homework_messages (telegram_id, message_id) VALUES (?, ?)",
				[(telegram_id, message_id) for message_id in message_ids],
			)


def get_unreported_homework_months(
	current_month: str, previous_month: str
) -> list[str]:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		return [
			row[0]
			for row in connection.execute(
				"""SELECT month_key FROM (
				       SELECT DISTINCT strftime('%Y-%m', created_at) AS month_key
				       FROM homeworks
				       WHERE strftime('%Y-%m', created_at) < ?
				         AND strftime('%Y-%m', created_at) IS NOT NULL
				       UNION SELECT ? AS month_key
				   )
			   WHERE month_key NOT IN (SELECT month_key FROM monthly_reports)
			     AND month_key < ?
			   ORDER BY month_key""",
				(current_month, previous_month, current_month),
			).fetchall()
		]


def get_monthly_homework_report(
	month_start: str, next_month_start: str
) -> tuple[int, list[tuple[str, int, int, int]]]:
	"""Summarize homework completion as of the end of the requested month."""
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		total_homeworks = connection.execute(
			"""SELECT COUNT(*) FROM homeworks
			   WHERE created_at >= ? AND created_at < ?""",
			(month_start, next_month_start),
		).fetchone()[0]
		students = connection.execute(
			"""SELECT COALESCE(NULLIF(u.nickname, ''), u.full_name),
			   SUM(CASE WHEN hu.status = 'completed'
			        AND hu.completed_late = 0 THEN 1 ELSE 0 END) AS on_time,
			   SUM(CASE WHEN hu.status = 'completed'
			        AND hu.completed_late = 1 THEN 1 ELSE 0 END) AS late,
			   SUM(CASE WHEN hu.status != 'completed' THEN 1 ELSE 0 END) AS unfinished
			   FROM homework_users AS hu
			   JOIN homeworks AS h ON h.id = hu.homework_id
			   JOIN users AS u ON u.telegram_id = hu.telegram_id
			   WHERE h.created_at >= ? AND h.created_at < ?
			   GROUP BY u.telegram_id
			   ORDER BY u.nickname COLLATE NOCASE, u.full_name COLLATE NOCASE""",
			(month_start, next_month_start),
		).fetchall()
		return total_homeworks, [
			(name, on_time or 0, late or 0, unfinished or 0)
			for name, on_time, late, unfinished in students
		]


def mark_monthly_report_sent(month_key: str) -> None:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			connection.execute(
				"INSERT OR IGNORE INTO monthly_reports (month_key) VALUES (?)",
				(month_key,),
			)


def get_pending_users() -> list[tuple[int, str, str | None]]:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		return connection.execute(
			"""SELECT telegram_id, full_name, username FROM users
			   WHERE status = 'pending' ORDER BY created_at"""
		).fetchall()


def create_homework(
	task: str, start_page: int | None = None, end_page: int | None = None
) -> tuple[int, list[int]]:
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			cursor = connection.execute(
				"""INSERT INTO homeworks (start_page, end_page, deadline, task)
				   VALUES (?, ?, '', ?)""",
				(start_page or 0, end_page or 0, task),
			)
			homework_id = int(cursor.lastrowid)
			connection.execute(
				"""INSERT INTO homework_users (homework_id, telegram_id)
				   SELECT ?, telegram_id FROM users WHERE status = 'approved'""",
				(homework_id,),
			)
			user_ids = [
				row[0]
				for row in connection.execute(
					"SELECT telegram_id FROM homework_users WHERE homework_id = ?",
					(homework_id,),
				).fetchall()
			]

	return homework_id, user_ids


def get_archived_pending_homeworks(telegram_id: int) -> list[tuple[int, str]]:
	"""Return archived unfinished work only when no active work remains."""
	archive_expired_homeworks()
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		active_pending = connection.execute(
			"""SELECT 1 FROM homework_users AS hu
			   JOIN homeworks AS h ON h.id = hu.homework_id
			   WHERE hu.telegram_id = ? AND hu.status = 'pending'
			   AND h.status = 'active' LIMIT 1""",
			(telegram_id,),
		).fetchone()
		if active_pending:
			return []
		return connection.execute(
			"""SELECT h.id,
			   CASE WHEN h.task != '' THEN h.task
			        ELSE printf('%d-betdan %d-betgacha', h.start_page, h.end_page) END
			   FROM homeworks AS h
			   JOIN homework_users AS hu ON hu.homework_id = h.id
			   WHERE hu.telegram_id = ? AND hu.status = 'pending'
			   AND h.status IN ('expired', 'done') ORDER BY h.id DESC""",
			(telegram_id,),
		).fetchall()


def archive_expired_homeworks() -> None:
	"""Move assignments out of active state 24 hours after creation."""
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			connection.execute(
				"""UPDATE homeworks SET status = 'expired'
				   WHERE status = 'active'
				   AND datetime(created_at, '+24 hours') <= CURRENT_TIMESTAMP"""
			)


def mark_homework_done(homework_id: int) -> bool:
	archive_expired_homeworks()
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			cursor = connection.execute(
				"UPDATE homeworks SET status = 'done' WHERE id = ? AND status = 'active'",
				(homework_id,),
			)
			return cursor.rowcount > 0


def get_active_homeworks(telegram_id: int) -> list[tuple[int, str]]:
	archive_expired_homeworks()
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			connection.execute(
				"""INSERT OR IGNORE INTO homework_users (homework_id, telegram_id)
				   SELECT id, ? FROM homeworks
				   WHERE status = 'active'
				   AND EXISTS (
					   SELECT 1 FROM users
					   WHERE telegram_id = ? AND status = 'approved'
				   )""",
				(telegram_id, telegram_id),
			)
			return connection.execute(
				"""SELECT h.id,
				   CASE WHEN h.task != '' THEN h.task
				        ELSE printf('%d-betdan %d-betgacha', h.start_page, h.end_page) END
				   FROM homeworks AS h
				   JOIN homework_users AS hu ON hu.homework_id = h.id
				   WHERE hu.telegram_id = ? AND hu.status = 'pending'
				   AND h.status = 'active'
				   ORDER BY h.id""",
				(telegram_id,),
			).fetchall()


def complete_homework(homework_id: int, telegram_id: int) -> str:
	archive_expired_homeworks()
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		with connection:
			user = connection.execute(
				"SELECT status FROM users WHERE telegram_id = ?", (telegram_id,)
			).fetchone()
			if user is None or user[0] != "approved":
				return "not_approved"

			homework = connection.execute(
				"SELECT status FROM homeworks WHERE id = ?",
				(homework_id,),
			).fetchone()
			if homework is None:
				return "not_assigned"

			recipient = connection.execute(
				"""SELECT status FROM homework_users
				   WHERE homework_id = ? AND telegram_id = ?""",
				(homework_id, telegram_id),
			).fetchone()
			if recipient is None:
				return "not_assigned"
			if recipient[0] == "completed":
				return "already_completed"
			late = homework[0] != "active"

			connection.execute(
				"""UPDATE homework_users
				   SET status = 'completed', completed_at = CURRENT_TIMESTAMP,
				       completed_late = ?
				   WHERE homework_id = ? AND telegram_id = ? AND status = 'pending'""",
				(int(late), homework_id, telegram_id),
			)
			return "late" if late else "completed"


def get_homework_report(
	homework_id: int | None = None,
	active_only: bool = True,
) -> list[tuple[int, str, str, list[tuple[str, str | None, str]]]]:
	archive_expired_homeworks()
	with closing(sqlite3.connect(DATABASE_PATH)) as connection:
		if homework_id is None:
			query = """SELECT id,
				   CASE WHEN task != '' THEN task
				        ELSE printf('%d-betdan %d-betgacha', start_page, end_page) END,
				   status
				   FROM homeworks"""
			if active_only:
				query += " WHERE status = 'active'"
			query += " ORDER BY id DESC"
			homeworks = connection.execute(query).fetchall()
		else:
			homeworks = connection.execute(
				"""SELECT id,
				   CASE WHEN task != '' THEN task
				        ELSE printf('%d-betdan %d-betgacha', start_page, end_page) END
				   , status FROM homeworks WHERE id = ?""",
				(homework_id,),
			).fetchall()

		reports = []
		for current_id, task, status in homeworks:
			students = connection.execute(
				"""SELECT COALESCE(NULLIF(u.nickname, ''), u.full_name),
				   u.username,
				   CASE WHEN hu.status = 'completed' AND hu.completed_late = 1
				        THEN 'late' ELSE hu.status END
				   FROM homework_users AS hu
				   JOIN users AS u ON u.telegram_id = hu.telegram_id
				   WHERE hu.homework_id = ? ORDER BY u.full_name COLLATE NOCASE""",
				(current_id,),
			).fetchall()
			reports.append((current_id, task, status, students))
		return reports
