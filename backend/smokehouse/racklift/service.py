"""sm_f03 挂架升降的领域服务：门禁、互斥牌、同事务整笔与唯一台账。

阅读血缘顺序对应任务要求：载重空桩（本模块门禁）→ 挂杆册
（``hang_rods`` / ``hang_rods.grid``）→ 房次册（``kiln_runs`` /
``lookup.require_run``）→ 互斥牌（``rack_lift_plates``）。
"""

from __future__ import annotations

import secrets
import sqlite3

from backend.smokehouse.clock import now_text
from backend.smokehouse.db import connect
from backend.smokehouse.gates.rod_load_review import TITLE
from backend.smokehouse.lookup import Missing, require_rod, require_run
from backend.smokehouse.vocab import RACK_NAMES

MAX_LEVEL = max(RACK_NAMES)  # 2 = 升满


class RackLiftError(Exception):
    """挂架升降业务异常基类。"""


class RackBusy(RackLiftError):
    """互斥牌被另一路持有：争用失败，HTTP 映射 409。"""


class RackConflict(RackLiftError):
    """提交时挂杆册已被改动或台账约束冲突：本次作废，HTTP 映射 409。"""


class _Reject(Exception):
    """内部信号：门禁未过，携带已构造好的退回回包，事务回滚不落任何写。"""

    def __init__(self, payload: dict):
        self.payload = payload
        super().__init__(payload.get("outcome", "rejected"))


# ---------------------------------------------------------------------------
# 只读 helpers
# ---------------------------------------------------------------------------


def ledger_load_kg(conn: sqlite3.Connection, run_code: str, rod_no: str) -> float:
    """载重栏以 rod_hangs 在挂台账为准（血缘边挂挂杆册/房次册），不信请求填报。"""
    row = conn.execute(
        "SELECT COALESCE(SUM(wet_kg), 0) AS kg FROM rod_hangs "
        "WHERE run_code = ? AND rod_no = ?",
        (run_code, rod_no),
    ).fetchone()
    return round(float(row["kg"] or 0.0), 3)


def _resolve_rod(run_code: str, rod_no: str) -> tuple[dict, dict, float]:
    conn = connect()
    try:
        run = require_run(conn, run_code)
        rod = require_rod(conn, run["room_code"], rod_no)
        load_kg = ledger_load_kg(conn, run_code, rod_no)
        return run, rod, load_kg
    finally:
        conn.close()


def _rack_name(level: int) -> str:
    return RACK_NAMES.get(int(level), "未知")


def _observation(run: dict, rod: dict, load_kg: float, *, operator: str = "") -> dict:
    return {
        "operator": operator,
        "run_code": run["run_code"],
        "room_code": run["room_code"],
        "room_name": run.get("room_name", ""),
        "rod_no": rod["rod_no"],
        "load_reviewed": bool(rod["load_reviewed"]),
        "rack_level": int(rod["rack_level"]),
        "rack_name": _rack_name(rod["rack_level"]),
        "ledger_load_kg": round(float(load_kg or 0.0), 3),
    }


def _payload(
    *,
    path: str,
    committed: bool,
    outcome: str,
    message: str,
    observation: dict,
    entry: dict | None = None,
    wish: dict | None = None,
) -> dict:
    return {
        "ok": committed,
        "cut": 3,
        "title": TITLE,
        "path": path,
        "committed": committed,
        "status": "committed" if committed else outcome,
        "outcome": outcome,
        "message": message,
        "observation": observation,
        "entry": entry,
        "wish": wish,
    }


def _reject(
    *,
    path: str,
    outcome: str,
    message: str,
    run: dict,
    rod: dict,
    load_kg: float,
    operator: str,
    wish: dict | None = None,
) -> _Reject:
    return _Reject(
        _payload(
            path=path,
            committed=False,
            outcome=outcome,
            message=message,
            observation=_observation(run, rod, load_kg, operator=operator),
            entry=None,
            wish=wish,
        )
    )


def get_wish(wish_id: int) -> dict | None:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM rack_raise_wishes WHERE id = ?", (wish_id,)
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def list_wishes(run_code: str | None = None) -> list[dict]:
    conn = connect()
    try:
        if run_code:
            rows = conn.execute(
                "SELECT * FROM rack_raise_wishes WHERE run_code = ? ORDER BY id DESC",
                (run_code,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM rack_raise_wishes ORDER BY id DESC"
            ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def list_events(run_code: str | None = None, rod_no: str | None = None) -> list[dict]:
    sql = "SELECT * FROM rack_lift_events WHERE 1=1"
    params: list = []
    if run_code:
        sql += " AND run_code = ?"
        params.append(run_code)
    if rod_no:
        sql += " AND rod_no = ?"
        params.append(rod_no)
    sql += " ORDER BY id ASC"
    conn = connect()
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def list_plates() -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT * FROM rack_lift_plates ORDER BY acquired_at"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 互斥牌：一杆一牌，原子认领，用完归还
# ---------------------------------------------------------------------------


def _log_plate(
    conn: sqlite3.Connection,
    *,
    room_code: str,
    rod_no: str,
    token: str | None,
    txn_id: str,
    path: str,
    action: str,
    detail: str,
) -> None:
    conn.execute(
        """
        INSERT INTO rack_lift_token_log
          (room_code, rod_no, token, txn_id, path, action, detail, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (room_code, rod_no, token, txn_id, path, action, detail, now_text()),
    )


def acquire_plate(
    *, room_code: str, rod_no: str, txn_id: str, path: str, operator: str
) -> dict:
    """认领 R3C2 这类杆的升架互斥牌。牌面已存在则 RackBusy（HTTP 409）。"""
    token = secrets.token_hex(12)
    acquired_at = now_text()
    conn = connect()
    try:
        try:
            conn.execute(
                """
                INSERT INTO rack_lift_plates
                  (room_code, rod_no, token, txn_id, path, holder, acquired_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (room_code, rod_no, token, txn_id, path, operator, acquired_at),
            )
            _log_plate(
                conn,
                room_code=room_code,
                rod_no=rod_no,
                token=token,
                txn_id=txn_id,
                path=path,
                action="claim",
                detail=f"{operator} 认领升架互斥牌",
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            held = conn.execute(
                "SELECT holder, path, acquired_at, txn_id FROM rack_lift_plates "
                "WHERE room_code = ? AND rod_no = ?",
                (room_code, rod_no),
            ).fetchone()
            if held is not None:
                detail = (
                    f"互斥牌被 {held['holder']} 的 {held['path']} 路持有"
                    f"（认领于 {held['acquired_at']}，txn={held['txn_id']}）"
                )
            else:
                detail = "互斥牌主键冲突"
            _log_plate(
                conn,
                room_code=room_code,
                rod_no=rod_no,
                token=token,
                txn_id=txn_id,
                path=path,
                action="deny",
                detail=detail,
            )
            conn.commit()
            raise RackBusy(f"{room_code} {rod_no} 升架互斥牌被占，第二路不得并升：{detail}") from None
        return {
            "token": token,
            "room_code": room_code,
            "rod_no": rod_no,
            "txn_id": txn_id,
            "acquired_at": acquired_at,
        }
    finally:
        conn.close()


def release_plate(*, room_code: str, rod_no: str, token: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "DELETE FROM rack_lift_plates WHERE room_code = ? AND rod_no = ? AND token = ?",
            (room_code, rod_no, token),
        )
        _log_plate(
            conn,
            room_code=room_code,
            rod_no=rod_no,
            token=token,
            txn_id="",
            path="",
            action="release",
            detail="升架事务结束，归还互斥牌",
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 唯一提交核心：门禁 + 同事务写复核账/台账 + 条件更新挂杆册
# ---------------------------------------------------------------------------


def _commit_lift(
    *,
    path: str,
    run_code: str,
    rod_no: str,
    operator: str,
    txn_id: str,
    plate_token: str,
    review_passed: bool = True,
    load_kg: float | None = None,
    to_level: int | None = None,
    wish_id: int | None = None,
) -> dict:
    conn = connect()
    try:
        # 立即拿写锁：并发的同类事务在这一步排队，配合互斥牌形成双保险
        conn.execute("BEGIN IMMEDIATE")
        run = require_run(conn, run_code)
        rod = require_rod(conn, run["room_code"], rod_no)
        ledger_load = ledger_load_kg(conn, run_code, rod_no)
        now = now_text()

        # 幂等最先：同一 txn_id 的重放只认第一笔落库，不许反口、不新增档，
        # 也不受当前档位/门禁状态影响（重放的是已经说定的那笔）。
        prior = conn.execute(
            "SELECT * FROM rack_lift_events WHERE txn_id = ?", (txn_id,)
        ).fetchone()
        if prior is not None:
            conn.rollback()
            event = dict(prior)
            return _payload(
                path=path,
                committed=True,
                outcome="duplicate_txn",
                message=f"同一笔升架落库 {txn_id} 已说定，重放不重复落库",
                observation=_observation(run, rod, ledger_load, operator=operator),
                entry={
                    "txn_id": event["txn_id"],
                    "event_id": event["id"],
                    "review_id": event["review_id"],
                    "wish_id": event["wish_id"],
                    "from_level": event["from_level"],
                    "to_level": event["to_level"],
                    "plate_token": event["plate_token"],
                },
                wish=get_wish(event["wish_id"]) if event["wish_id"] else None,
            )

        # --- 门禁（顺序被三个失败测分别钉住） -----------------------------
        if path == "jia" and not review_passed:
            raise _reject(
                path=path,
                outcome="review_not_passed",
                message=f"{run['room_name']}{rod_no} 复核结论未通过，复核与升架整笔退回，挂架保持{_rack_name(rod['rack_level'])}",
                run=run, rod=rod, load_kg=ledger_load, operator=operator,
            )

        if ledger_load <= 0:
            raise _reject(
                path=path,
                outcome="load_empty",
                message=(
                    f"{run['room_name']}{rod_no} 载重栏为空（无在挂湿重），"
                    "载重空桩作废：未复核/空载重不得升降挂架，整笔退回，档位平置"
                ),
                run=run, rod=rod, load_kg=ledger_load, operator=operator,
                wish=get_wish(wish_id) if wish_id is not None else None,
            )

        if path == "bump" and not bool(rod["load_reviewed"]):
            raise _reject(
                path=path,
                outcome="review_not_passed",
                message=f"{run['room_name']}{rod_no} 载重未复核，挂架保持{_rack_name(rod['rack_level'])}",
                run=run, rod=rod, load_kg=ledger_load, operator=operator,
            )

        current = int(rod["rack_level"])
        if current >= MAX_LEVEL:
            raise _reject(
                path=path,
                outcome="already_full",
                message=f"{rod_no} 已是{_rack_name(MAX_LEVEL)}，不再升档",
                run=run, rod=rod, load_kg=ledger_load, operator=operator,
            )

        target = int(to_level) if to_level is not None else current + 1
        if target != current + 1 or target > MAX_LEVEL:
            raise _reject(
                path=path,
                outcome="bad_level",
                message=f"{rod_no} 只能从{_rack_name(current)}相邻升一档，请求目标档非法（{target}）",
                run=run, rod=rod, load_kg=ledger_load, operator=operator,
            )

        wish = get_wish(wish_id) if wish_id is not None else None
        if path == "yi" and (wish is None or wish["status"] != "pending"):
            raise _reject(
                path=path,
                outcome="wish_closed",
                message="升架愿望不存在或已处理，不能据此原子升正",
                run=run, rod=rod, load_kg=ledger_load, operator=operator, wish=wish,
            )

        # --- 同事务落库：复核结论（甲/乙） → 挂杆册档位 → 升架台账 --------
        review_id = None
        if path in ("jia", "yi"):
            confirmed = float(load_kg) if load_kg is not None else ledger_load
            if path == "jia":
                conclusion = (
                    f"甲路径整笔复核通过：{rod_no} 在挂载重合计 {confirmed:g} 公斤，"
                    "复核结论与挂架高度同一事务落库"
                )
            else:
                conclusion = (
                    f"乙路径复核通过：愿望 {wish['wish_code']}（{wish['reason']}）"
                    "复核后原子升正"
                )
            review_cur = conn.execute(
                """
                INSERT INTO rod_load_reviews
                  (txn_id, room_code, run_code, rod_no, review_passed, load_kg,
                   path, conclusion, operator, created_at)
                VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
                """,
                (txn_id, run["room_code"], run_code, rod_no, confirmed,
                 path, conclusion, operator, now),
            )
            review_id = int(review_cur.lastrowid)

        updated = conn.execute(
            "UPDATE hang_rods SET load_reviewed = 1, rack_level = ? "
            "WHERE room_code = ? AND rod_no = ? AND rack_level = ?",
            (target, run["room_code"], rod_no, current),
        ).rowcount
        if updated != 1:
            raise RackConflict(
                f"{rod_no} 挂杆册档位在提交前被改动（读到 {current}），本次升架作废"
            )

        try:
            event_cur = conn.execute(
                """
                INSERT INTO rack_lift_events
                  (txn_id, path, room_code, run_code, rod_no, from_level, to_level,
                   review_id, wish_id, plate_token, operator, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (txn_id, path, run["room_code"], run_code, rod_no,
                 current, target, review_id, wish_id, plate_token, operator, now),
            )
        except sqlite3.IntegrityError as exc:
            raise RackConflict(f"升架台账约束冲突（并发重复档位）：{exc}") from exc
        event_id = int(event_cur.lastrowid)

        if path == "yi" and wish_id is not None:
            wish_upd = conn.execute(
                "UPDATE rack_raise_wishes SET status = 'approved', approved_at = ?, "
                "approved_by = ?, event_id = ? WHERE id = ? AND status = 'pending'",
                (now, operator, event_id, wish_id),
            ).rowcount
            if wish_upd != 1:
                raise RackConflict(f"升架愿望 {wish_id} 已被处理，不能重复批准")

        conn.commit()

        rod_after = dict(rod)
        rod_after["rack_level"] = target
        rod_after["load_reviewed"] = 1
        message = (
            f"{run['room_name']}{rod_no} 载重已复核，挂架从{_rack_name(current)}"
            f"升到{_rack_name(target)}（{path} 路径，同事务落库）"
        )
        return _payload(
            path=path,
            committed=True,
            outcome="committed",
            message=message,
            observation=_observation(run, rod_after, ledger_load, operator=operator),
            entry={
                "txn_id": txn_id,
                "event_id": event_id,
                "review_id": review_id,
                "wish_id": wish_id,
                "from_level": current,
                "to_level": target,
                "plate_token": plate_token,
            },
            wish=get_wish(wish_id) if wish_id is not None else None,
        )
    except _Reject as rejected:
        conn.rollback()
        return rejected.payload
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _run_with_plate(
    *,
    path: str,
    run_code: str,
    rod_no: str,
    operator: str,
    txn_id: str,
    commit_kwargs: dict,
) -> dict:
    _run, rod, _load = _resolve_rod(run_code, rod_no)
    plate = acquire_plate(
        room_code=_run["room_code"],
        rod_no=rod_no,
        txn_id=txn_id,
        path=path,
        operator=operator,
    )
    try:
        return _commit_lift(
            path=path,
            run_code=run_code,
            rod_no=rod_no,
            operator=operator,
            txn_id=txn_id,
            plate_token=plate["token"],
            **commit_kwargs,
        )
    finally:
        release_plate(
            room_code=_run["room_code"], rod_no=rod_no, token=plate["token"]
        )


# ---------------------------------------------------------------------------
# 三条入口
# ---------------------------------------------------------------------------


def commit_jia(
    run_code: str,
    rod_no: str,
    *,
    operator: str,
    review_passed: bool = True,
    load_kg: float | None = None,
    to_level: int | None = None,
    txn_id: str | None = None,
) -> dict:
    """甲路径：复核结论 + 挂架高度同事务整笔；不成立整笔退回。"""
    txn_id = txn_id or f"jia-{secrets.token_hex(8)}"
    return _run_with_plate(
        path="jia",
        run_code=run_code,
        rod_no=rod_no,
        operator=operator,
        txn_id=txn_id,
        commit_kwargs={
            "review_passed": bool(review_passed),
            "load_kg": load_kg,
            "to_level": to_level,
        },
    )


def commit_bump(
    run_code: str,
    rod_no: str,
    *,
    operator: str,
    txn_id: str | None = None,
) -> dict:
    """争用顶档：杆已复核且载重非空时，互斥牌保护下相邻升一档。"""
    txn_id = txn_id or f"bump-{secrets.token_hex(8)}"
    return _run_with_plate(
        path="bump",
        run_code=run_code,
        rod_no=rod_no,
        operator=operator,
        txn_id=txn_id,
        commit_kwargs={},
    )


def create_wish(
    run_code: str, rod_no: str, *, operator: str, reason: str | None = None
) -> dict:
    """乙路径第一步：升架愿望记入影子匣；正式高度不动。"""
    conn = connect()
    try:
        run = require_run(conn, run_code)
        rod = require_rod(conn, run["room_code"], rod_no)
        ledger_load = ledger_load_kg(conn, run_code, rod_no)
        wish_code = f"WISH-{run_code}-{rod_no}-{secrets.token_hex(4)}"
        now = now_text()
        text = reason or (
            f"{operator} 申请把 {rod_no} 升一档；愿望先入影子匣，"
            f"复核通过前正式高度保持{_rack_name(rod['rack_level'])}"
        )
        cur = conn.execute(
            """
            INSERT INTO rack_raise_wishes
              (wish_code, room_code, run_code, rod_no, reason, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?)
            """,
            (wish_code, run["room_code"], run_code, rod_no, text, now),
        )
        conn.commit()
        wish_id = int(cur.lastrowid)
    finally:
        conn.close()

    wish = get_wish(wish_id)
    message = (
        f"{run['room_name']}{rod_no} 的升架愿望已记入影子匣 {wish_code}，"
        f"复核通过前挂架正式高度保持{_rack_name(rod['rack_level'])}"
    )
    return _payload(
        path="yi",
        committed=False,
        outcome="wish_recorded",
        message=message,
        observation=_observation(run, rod, ledger_load, operator=operator),
        entry=None,
        wish=wish,
    )


def approve_wish(
    wish_id: int, *, operator: str, review_passed: bool = True
) -> dict:
    """乙路径第二步：复核通过后，经唯一提交核心原子升正。"""
    wish = get_wish(wish_id)
    if wish is None:
        raise Missing(f"升架愿望不存在：{wish_id}")

    if wish["status"] == "approved" and wish.get("event_id"):
        events = list_events(run_code=wish["run_code"], rod_no=wish["rod_no"])
        prior = next((e for e in events if e["id"] == wish["event_id"]), None)
        if prior is not None:
            return _payload(
                path="yi",
                committed=True,
                outcome="duplicate_txn",
                message=f"愿望 {wish['wish_code']} 已原子升正，不重复落库",
                observation={},
                entry={
                    "txn_id": prior["txn_id"],
                    "event_id": prior["id"],
                    "review_id": prior["review_id"],
                    "wish_id": prior["wish_id"],
                    "from_level": prior["from_level"],
                    "to_level": prior["to_level"],
                    "plate_token": prior["plate_token"],
                },
                wish=wish,
            )

    txn_id = f"yi-{wish['wish_code']}"
    return _run_with_plate(
        path="yi",
        run_code=wish["run_code"],
        rod_no=wish["rod_no"],
        operator=operator,
        txn_id=txn_id,
        commit_kwargs={
            "review_passed": bool(review_passed),
            "wish_id": wish["id"],
        },
    )
