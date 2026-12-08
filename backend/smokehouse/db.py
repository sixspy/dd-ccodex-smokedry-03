"""SQLite 连接和表。库文件由 SMOKE_DB 指定，缺省落在仓库 data 目录。"""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name TEXT NOT NULL,
  role_name TEXT NOT NULL,
  home_room TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  username TEXT NOT NULL REFERENCES users(username),
  issued_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rooms (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  wood TEXT NOT NULL,
  door_latched INTEGER NOT NULL,
  vent_position TEXT NOT NULL,
  ash_cleared INTEGER NOT NULL,
  probe_drift_pct REAL NOT NULL,
  rows_n INTEGER NOT NULL,
  cols_n INTEGER NOT NULL,
  rated_kg REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS kiln_runs (
  id INTEGER PRIMARY KEY,
  room_code TEXT NOT NULL REFERENCES rooms(code),
  run_code TEXT NOT NULL UNIQUE,
  batch_label TEXT NOT NULL,
  species TEXT NOT NULL,
  phase TEXT NOT NULL,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  target_density_lo REAL NOT NULL,
  target_density_hi REAL NOT NULL,
  target_rh_lo REAL NOT NULL,
  target_rh_hi REAL NOT NULL,
  chill_hold_until TEXT,
  trial_only INTEGER NOT NULL,
  sale_marked INTEGER NOT NULL,
  wet_kg REAL,
  dry_kg REAL,
  vent_at_draw TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hang_rods (
  id INTEGER PRIMARY KEY,
  room_code TEXT NOT NULL REFERENCES rooms(code),
  rod_no TEXT NOT NULL,
  row_ix INTEGER NOT NULL,
  col_ix INTEGER NOT NULL,
  rated_kg REAL NOT NULL,
  load_reviewed INTEGER NOT NULL,
  rack_level INTEGER NOT NULL DEFAULT 0,
  UNIQUE (room_code, rod_no)
);

CREATE TABLE IF NOT EXISTS rod_hangs (
  id INTEGER PRIMARY KEY,
  run_code TEXT NOT NULL REFERENCES kiln_runs(run_code),
  rod_no TEXT NOT NULL,
  blank_lot TEXT NOT NULL,
  origin_room TEXT NOT NULL,
  species TEXT NOT NULL,
  wet_kg REAL NOT NULL,
  pieces INTEGER NOT NULL,
  hung_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS curve_points (
  id INTEGER PRIMARY KEY,
  run_code TEXT NOT NULL REFERENCES kiln_runs(run_code),
  sampled_at TEXT NOT NULL,
  density REAL NOT NULL,
  humidity REAL NOT NULL,
  probe_id TEXT NOT NULL,
  official INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS flavor_draws (
  id INTEGER PRIMARY KEY,
  run_code TEXT NOT NULL REFERENCES kiln_runs(run_code),
  rod_no TEXT NOT NULL,
  sample_code TEXT NOT NULL UNIQUE,
  drawn_at TEXT NOT NULL,
  returned_at TEXT,
  aroma REAL,
  color_score REAL,
  salt REAL,
  smoke_note REAL,
  verdict TEXT NOT NULL,
  outbound_score REAL
);

CREATE TABLE IF NOT EXISTS dehumidifier_slots (
  id INTEGER PRIMARY KEY,
  room_code TEXT NOT NULL REFERENCES rooms(code),
  slot_code TEXT NOT NULL UNIQUE,
  holder_run TEXT,
  held_until TEXT
);

CREATE TABLE IF NOT EXISTS shadow_isolates (
  id INTEGER PRIMARY KEY,
  run_code TEXT NOT NULL REFERENCES kiln_runs(run_code),
  rod_no TEXT NOT NULL,
  blank_lot TEXT NOT NULL,
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL
);

-- sm_f03：挂杆载重复核结论账。甲路径把复核结论与挂架高度放进同一事务，
-- 每笔结论带 txn_id，与 rack_lift_events 同笔血缘。
CREATE TABLE IF NOT EXISTS rod_load_reviews (
  id INTEGER PRIMARY KEY,
  txn_id TEXT NOT NULL UNIQUE,
  room_code TEXT NOT NULL,
  run_code TEXT NOT NULL REFERENCES kiln_runs(run_code),
  rod_no TEXT NOT NULL,
  review_passed INTEGER NOT NULL,
  load_kg REAL,
  path TEXT NOT NULL,
  conclusion TEXT NOT NULL,
  operator TEXT NOT NULL,
  created_at TEXT NOT NULL
);

-- sm_f03：乙路径的升架愿望影子匣。记愿望不动 hang_rods.rack_level，
-- 复核通过后由同一提交核心原子升正并回挂 event_id。
CREATE TABLE IF NOT EXISTS rack_raise_wishes (
  id INTEGER PRIMARY KEY,
  wish_code TEXT NOT NULL UNIQUE,
  room_code TEXT NOT NULL,
  run_code TEXT NOT NULL REFERENCES kiln_runs(run_code),
  rod_no TEXT NOT NULL,
  reason TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL,
  approved_at TEXT,
  approved_by TEXT,
  event_id INTEGER
);

-- sm_f03：升架唯一正式落库台账。甲/乙/bump 三路都只写这一张表并更新
-- hang_rods.rack_level；(杆, from, to) 唯一，杜绝并发下同一档留两条。
CREATE TABLE IF NOT EXISTS rack_lift_events (
  id INTEGER PRIMARY KEY,
  txn_id TEXT NOT NULL UNIQUE,
  path TEXT NOT NULL,
  room_code TEXT NOT NULL,
  run_code TEXT NOT NULL,
  rod_no TEXT NOT NULL,
  from_level INTEGER NOT NULL,
  to_level INTEGER NOT NULL,
  review_id INTEGER REFERENCES rod_load_reviews(id),
  wish_id INTEGER REFERENCES rack_raise_wishes(id),
  plate_token TEXT,
  operator TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (room_code, rod_no, from_level, to_level)
);

-- sm_f03：挂杆升降互斥牌（当前牌面，一杆一牌）。认领是原子 INSERT，
-- 抢不到主键冲突即 RackBusy；提交结束在同一流程里归还（DELETE）。
CREATE TABLE IF NOT EXISTS rack_lift_plates (
  room_code TEXT NOT NULL,
  rod_no TEXT NOT NULL,
  token TEXT NOT NULL UNIQUE,
  txn_id TEXT NOT NULL,
  path TEXT NOT NULL,
  holder TEXT NOT NULL,
  acquired_at TEXT NOT NULL,
  PRIMARY KEY (room_code, rod_no)
);

-- sm_f03：互斥牌领用/归还/拒领流水，争用测试与排障都读它。
CREATE TABLE IF NOT EXISTS rack_lift_token_log (
  id INTEGER PRIMARY KEY,
  room_code TEXT NOT NULL,
  rod_no TEXT NOT NULL,
  token TEXT,
  txn_id TEXT,
  path TEXT NOT NULL,
  action TEXT NOT NULL,
  detail TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_curve_run_time ON curve_points (run_code, sampled_at);
CREATE INDEX IF NOT EXISTS idx_hang_run ON rod_hangs (run_code);
CREATE INDEX IF NOT EXISTS idx_flavor_run ON flavor_draws (run_code);
CREATE INDEX IF NOT EXISTS idx_rack_events_rod ON rack_lift_events (room_code, rod_no);
CREATE INDEX IF NOT EXISTS idx_rack_wishes_run ON rack_raise_wishes (run_code, rod_no);
CREATE INDEX IF NOT EXISTS idx_reviews_rod ON rod_load_reviews (room_code, rod_no);
"""


def db_path() -> Path:
    raw = os.environ.get("SMOKE_DB")
    if raw:
        return Path(raw)
    return ROOT / "data" / "smokehouse.sqlite"


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # 并发双请求争同一根杆时，写锁等待而不是立刻 database is locked
    conn.execute("PRAGMA busy_timeout = 8000")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def one(conn: sqlite3.Connection, sql: str, params: tuple = ()):
    return conn.execute(sql, params).fetchone()


def all_rows(conn: sqlite3.Connection, sql: str, params: tuple = ()):
    return conn.execute(sql, params).fetchall()


def as_bool(value) -> bool:
    return bool(value)


def num(value, places: int = 3):
    if value is None:
        return None
    return round(float(value), places)


@contextmanager
def session():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
