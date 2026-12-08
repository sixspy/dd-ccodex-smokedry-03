"""sm_f03 · 甲路径：复核结论与挂架高度同事务整笔。

主链路：挂杆载重未复核禁升降挂架。
夹具（smokedry-03）：种子房次 R-2401（房 DH-1 东厢樟木房），杆 R3C2
在 unreviewed_rods.json 里未复核，且 hangs.json 中 R-2401 没有 R3C2 的
挂坯——载重栏空着，挂杆册档位必须平置（rack_level=0）。

失败测甲抓「载重空桩」：错误实现只信请求里的复核标记，未复核/空载重仍把
R3C2 写成半升（rack_level=1）。正确口径是整笔退回：复核结论与挂架高度
同事务，任一不成立则一笔都不落，挂杆册档位保持平置。
"""

from backend.smokehouse.db import connect

RUN_CODE = "R-2401"
ROOM_CODE = "DH-1"
ROD_NO = "R3C2"


def _cell(client, headers, rod_no=ROD_NO, run_code=RUN_CODE):
    resp = client.get(f"/api/smoke/kiln-runs/{run_code}/hang-rods", headers=headers)
    assert resp.status_code == 200, resp.text
    grid = resp.json()
    return next(cell for cell in grid["cells"] if cell["rod_no"] == rod_no), grid


def _db_rod(room_code=ROOM_CODE, rod_no=ROD_NO):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM hang_rods WHERE room_code = ? AND rod_no = ?",
            (room_code, rod_no),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def _table_count(table, where="", params=()):
    conn = connect()
    try:
        return int(
            conn.execute(
                f"SELECT COUNT(*) AS c FROM {table} {where}", params
            ).fetchone()["c"]
        )
    finally:
        conn.close()


def _insert_load_for_r3c2(lot="坯-甲-03", wet_kg=10.5):
    """给 R3C2 补上真实在挂载重（物理挂坯），用于甲路径成功笔。"""
    conn = connect()
    try:
        conn.execute(
            """
            INSERT INTO rod_hangs (
              run_code, rod_no, blank_lot, origin_room, species,
              wet_kg, pieces, hung_at
            ) VALUES (?, ?, ?, ?, '腊肉', ?, 6, '2026-04-11T06:00:00')
            """,
            (RUN_CODE, ROD_NO, lot, ROOM_CODE, wet_kg),
        )
        conn.commit()
    finally:
        conn.close()


def test_fixture_r3c2_is_empty_unreviewed_and_flat(authed):
    """先复现夹具：R-2401 / DH-1 / R3C2 未复核、载重空、档位平置。"""
    client, headers = authed
    cell, grid = _cell(client, headers)
    assert grid["run_code"] == RUN_CODE
    assert grid["room_code"] == ROOM_CODE
    assert cell["rod_no"] == ROD_NO
    assert cell["load_reviewed"] is False
    assert cell["rack_level"] == 0
    assert cell["rack_name"] == "平置"
    assert cell["occupied"] is False
    assert cell["wet_kg"] == 0
    assert cell["heat"] == 6.0  # 空杆固定暗底

    rod = _db_rod()
    assert rod is not None
    assert rod["load_reviewed"] == 0
    assert rod["rack_level"] == 0
    assert _table_count(
        "rod_hangs",
        "WHERE run_code = ? AND rod_no = ?",
        (RUN_CODE, ROD_NO),
    ) == 0
    assert grid["unreviewed_count"] == 1


def test_jia_forged_review_on_empty_load_is_whole_rollback(authed):
    """失败测甲：空载重桩上，即使请求伪称复核通过，整笔也必须退回。

    抓的正是「未复核仍把挂架写成半升」：甲路径把复核结论和挂架高度放进
    同事务整笔；载重栏空（载重空桩）则整笔作废，复核结论、升档事件都不
    落库，挂杆册 R3C2 仍是平置。
    """
    client, headers = authed
    txn_id = "jia-r3c2-empty-bogus-001"

    resp = client.post(
        "/api/smoke/rack-lift/jia/commit",
        headers=headers,
        json={
            "run_code": RUN_CODE,
            "rod_no": ROD_NO,
            # 伪称复核通过、报了载重——系统必须以挂杆册/在挂台账为准
            "review_passed": True,
            "load_kg": 12.0,
            "to_level": 1,
            "txn_id": txn_id,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["path"] == "jia"
    assert body["committed"] is False
    assert body["outcome"] == "load_empty"
    assert body["entry"] is None

    # 挂杆册档位平置、复核标记仍未复核——没有被写成半升
    rod = _db_rod()
    assert rod["load_reviewed"] == 0
    assert rod["rack_level"] == 0, "载重空桩上不得把 R3C2 写成半升"

    cell, _ = _cell(client, headers)
    assert cell["rack_level"] == 0
    assert cell["rack_name"] == "平置"
    assert cell["load_reviewed"] is False
    assert cell["heat"] == 6.0

    # 同事务的两半（复核结论 / 升架落库）都不得留下
    assert _table_count(
        "rod_load_reviews", "WHERE txn_id = ?", (txn_id,)
    ) == 0
    assert _table_count(
        "rack_lift_events", "WHERE txn_id = ?", (txn_id,)
    ) == 0


def test_jia_review_not_passed_also_rolls_back_everything(authed):
    """复核结论本身不通过时，同事务整笔退回，杆册不动。"""
    client, headers = authed
    txn_id = "jia-r3c2-fail-002"
    resp = client.post(
        "/api/smoke/rack-lift/jia/commit",
        headers=headers,
        json={
            "run_code": RUN_CODE,
            "rod_no": ROD_NO,
            "review_passed": False,
            "to_level": 1,
            "txn_id": txn_id,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["committed"] is False
    assert body["outcome"] == "review_not_passed"

    rod = _db_rod()
    assert rod["load_reviewed"] == 0
    assert rod["rack_level"] == 0
    assert _table_count(
        "rod_load_reviews", "WHERE txn_id = ?", (txn_id,)
    ) == 0
    assert _table_count(
        "rack_lift_events", "WHERE txn_id = ?", (txn_id,)
    ) == 0


def test_jia_commits_review_and_raise_together_after_real_load(authed):
    """甲路径成功笔：真实在挂载重 + 复核通过，复核结论与升档同事务落库。"""
    client, headers = authed
    _insert_load_for_r3c2()

    txn_id = "jia-r3c2-ok-003"
    resp = client.post(
        "/api/smoke/rack-lift/jia/commit",
        headers=headers,
        json={
            "run_code": RUN_CODE,
            "rod_no": ROD_NO,
            "review_passed": True,
            "load_kg": 10.5,
            "to_level": 1,
            "txn_id": txn_id,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["committed"] is True, body
    assert body["outcome"] == "committed"
    entry = body["entry"]
    assert entry["txn_id"] == txn_id
    assert entry["from_level"] == 0
    assert entry["to_level"] == 1
    assert entry["review_id"] is not None
    assert entry["event_id"] is not None

    # 挂杆册：复核标记翻正，档位平置 → 半升
    rod = _db_rod()
    assert rod["load_reviewed"] == 1
    assert rod["rack_level"] == 1

    cell, _ = _cell(client, headers)
    assert cell["load_reviewed"] is True
    assert cell["rack_level"] == 1
    assert cell["rack_name"] == "半升"
    assert cell["occupied"] is True
    assert cell["wet_kg"] == 10.5

    # 复核结论账与升架台账由同一 txn_id 串起血缘边
    review = connect().execute(
        "SELECT * FROM rod_load_reviews WHERE txn_id = ?", (txn_id,)
    ).fetchone()
    assert review is not None
    assert review["review_passed"] == 1
    assert review["path"] == "jia"
    assert float(review["load_kg"]) == 10.5
    event = connect().execute(
        "SELECT * FROM rack_lift_events WHERE txn_id = ?", (txn_id,)
    ).fetchone()
    assert event is not None
    assert event["path"] == "jia"
    assert event["from_level"] == 0
    assert event["to_level"] == 1
    assert event["review_id"] == review["id"]
    assert event["plate_token"]  # 经过互斥牌


def test_jia_same_txn_id_is_idempotent_and_ledger_never_reverses(authed):
    """当日升架落库一旦说定不许反口：同 txn 重放只认第一笔，不新增档。"""
    client, headers = authed
    _insert_load_for_r3c2(lot="坯-甲-重放")
    payload = {
        "run_code": RUN_CODE,
        "rod_no": ROD_NO,
        "review_passed": True,
        "load_kg": 10.5,
        "to_level": 1,
        "txn_id": "jia-r3c2-once-004",
    }
    first = client.post(
        "/api/smoke/rack-lift/jia/commit", headers=headers, json=payload
    )
    assert first.status_code == 200, first.text
    assert first.json()["committed"] is True

    second = client.post(
        "/api/smoke/rack-lift/jia/commit", headers=headers, json=payload
    )
    assert second.status_code == 200, second.text
    again = second.json()
    assert again["committed"] is True
    assert again["outcome"] == "duplicate_txn"

    assert _table_count(
        "rack_lift_events",
        "WHERE room_code = ? AND rod_no = ?",
        (ROOM_CODE, ROD_NO),
    ) == 1
    assert _table_count(
        "rod_load_reviews",
        "WHERE room_code = ? AND rod_no = ?",
        (ROOM_CODE, ROD_NO),
    ) == 1
    assert _db_rod()["rack_level"] == 1
