"""sm_f03 · 乙路径：升架愿望先入影子匣，复核通过后再原子升正。

失败测乙抓「曲线册旁的热力涂色」：房次曲线台底下那条挂杆热力涂色带
（curve_desk.js 的 heat-strip）和挂杆热力页（rod_heat.js）读的是同一份
挂杆册 grid。乙路径在「记愿望」阶段绝不能动正式高度——R3C2 必须还在
平置，热力分值仍是空杆暗底 6.0；只有复核通过的那一笔原子提交后，正式
档位才变成半升，且涂色所依据的热力分不因升架本身而变。

正确性口径：升架只承认 rack_lift_events + hang_rods.rack_level 这一种
落库，甲、乙两路都走同一个提交核心与同一块互斥牌，不得各写各的。
"""

from backend.smokehouse.db import connect

RUN_CODE = "R-2401"
ROOM_CODE = "DH-1"
R3C2 = "R3C2"
R1C1 = "R1C1"  # 上层格子（ROW_NAMES[1] = 上层），种子已复核且挂着坯-A


def _grid(client, headers, run_code=RUN_CODE):
    resp = client.get(f"/api/smoke/kiln-runs/{run_code}/hang-rods", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _cell(grid, rod_no):
    return next(cell for cell in grid["cells"] if cell["rod_no"] == rod_no)


def _db_rod(rod_no):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM hang_rods WHERE room_code = ? AND rod_no = ?",
            (ROOM_CODE, rod_no),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def _count(table, where="", params=()):
    conn = connect()
    try:
        return int(
            conn.execute(
                f"SELECT COUNT(*) AS c FROM {table} {where}", params
            ).fetchone()["c"]
        )
    finally:
        conn.close()


def test_curve_book_heat_strip_and_rod_page_share_ledger(client):
    """五页链路里「曲线册旁的热力涂色」确实挂在挂杆册数据上。"""
    strip_js = client.get("/js/curve_desk.js")
    heat_js = client.get("/js/rod_heat.js")
    color_js = client.get("/js/heat_color.js")
    assert strip_js.status_code == 200
    assert heat_js.status_code == 200
    assert color_js.status_code == 200
    # 曲线台底部的热力涂色带按 cell.heat 上色、点格子跳挂杆页
    assert "heat-strip" in strip_js.text
    assert "heatColor(cell.heat)" in strip_js.text
    assert '$emit(\'pick\', cell.rod_no)' in strip_js.text
    # 挂杆热力页的档位读数来自挂杆册 rack_name
    assert "rack_name" in heat_js.text
    assert "heatColor(cell.heat)" in heat_js.text
    # 涂色函数是纯分值映射
    assert "export function heatColor" in color_js.text


def test_yi_wish_in_shadow_box_keeps_r3c2_flat(authed):
    """失败测乙：只记升架愿望时，曲线册旁热力格里 R3C2 架还在平置。"""
    client, headers = authed

    # 先取记账前的涂色分值
    before = _cell(_grid(client, headers), R3C2)
    assert before["rack_level"] == 0
    assert before["rack_name"] == "平置"
    assert before["heat"] == 6.0

    resp = client.post(
        "/api/smoke/rack-lift/yi/wish",
        headers=headers,
        json={
            "run_code": RUN_CODE,
            "rod_no": R3C2,
            "reason": "smokedry-03 东厢 R3C2 升半升愿望，待载重复核",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["path"] == "yi"
    assert body["committed"] is False
    assert body["outcome"] == "wish_recorded"
    wish = body["wish"]
    assert wish is not None
    assert wish["status"] == "pending"
    assert wish["rod_no"] == R3C2
    wish_id = wish["id"]

    # 影子匣（愿望账）里有一条待办
    listed = client.get(
        "/api/smoke/rack-lift/wishes",
        params={"run_code": RUN_CODE},
        headers=headers,
    )
    assert listed.status_code == 200, listed.text
    wishes = listed.json()
    assert any(w["id"] == wish_id and w["status"] == "pending" for w in wishes)

    # 正式高度一动不动：挂杆册 + 曲线台热力带同源 grid
    rod = _db_rod(R3C2)
    assert rod["rack_level"] == 0
    assert rod["load_reviewed"] == 0
    after = _cell(_grid(client, headers), R3C2)
    assert after["rack_level"] == 0
    assert after["rack_name"] == "平置"
    assert after["load_reviewed"] is False
    assert after["heat"] == before["heat"] == 6.0
    assert _count("rack_lift_events", "WHERE rod_no = ?", (R3C2,)) == 0


def test_yi_approve_empty_load_still_stays_flat(authed):
    """乙路径复核通过这一步也过不了载重空桩：R3C2 空载，批准仍原子拒绝。"""
    client, headers = authed
    wish = client.post(
        "/api/smoke/rack-lift/yi/wish",
        headers=headers,
        json={"run_code": RUN_CODE, "rod_no": R3C2, "reason": "乙-空桩批准"},
    ).json()["wish"]

    resp = client.post(
        f"/api/smoke/rack-lift/yi/wishes/{wish['id']}/approve",
        headers=headers,
        json={"review_passed": True, "operator_note": "复核员点了通过"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["committed"] is False
    assert body["outcome"] == "load_empty"

    # 愿望仍是 pending（没有冒充复核通过），正式架仍平置，无升架台账
    again = client.get(
        "/api/smoke/rack-lift/wishes",
        params={"run_code": RUN_CODE},
        headers=headers,
    ).json()
    stored = next(w for w in again if w["id"] == wish["id"])
    assert stored["status"] == "pending"
    assert _db_rod(R3C2)["rack_level"] == 0
    assert _cell(_grid(client, headers), R3C2)["rack_name"] == "平置"
    assert _count("rack_lift_events", "WHERE rod_no = ?", (R3C2,)) == 0


def test_yi_approve_atomically_raises_upper_rod_and_heat_color_unchanged(authed):
    """乙路径完整闭环在已复核有载重的上层杆 R1C1 上：

    记愿望时平置；复核通过后同一笔原子升正到半升，愿望与台账血缘相连；
    热力涂色分值仍只由载重/气候决定，升架不改涂色分。
    """
    client, headers = authed
    grid0 = _grid(client, headers)
    cell0 = _cell(grid0, R1C1)
    assert cell0["row_name"] == "上层"
    assert cell0["load_reviewed"] is True
    assert cell0["occupied"] is True
    assert cell0["rack_level"] == 0
    heat_before = cell0["heat"]

    wish_resp = client.post(
        "/api/smoke/rack-lift/yi/wish",
        headers=headers,
        json={"run_code": RUN_CODE, "rod_no": R1C1, "reason": "上层 R1C1 申请半升"},
    )
    assert wish_resp.status_code == 200, wish_resp.text
    wish = wish_resp.json()["wish"]

    # 愿望阶段正式高度不动
    assert _cell(_grid(client, headers), R1C1)["rack_level"] == 0

    approve = client.post(
        f"/api/smoke/rack-lift/yi/wishes/{wish['id']}/approve",
        headers=headers,
        json={"review_passed": True},
    )
    assert approve.status_code == 200, approve.text
    body = approve.json()
    assert body["committed"] is True, body
    assert body["outcome"] == "committed"
    assert body["path"] == "yi"
    entry = body["entry"]
    assert entry["from_level"] == 0
    assert entry["to_level"] == 1
    assert entry["wish_id"] == wish["id"]

    # 正式高度已原子升正，grid（曲线册旁色带与热力页同源）读到半升
    cell1 = _cell(_grid(client, headers), R1C1)
    assert cell1["rack_level"] == 1
    assert cell1["rack_name"] == "半升"
    assert cell1["heat"] == heat_before  # 升架不改变热力涂色分

    # 影子匣愿望销项并挂上事件
    wishes = client.get(
        "/api/smoke/rack-lift/wishes",
        params={"run_code": RUN_CODE},
        headers=headers,
    ).json()
    stored = next(w for w in wishes if w["id"] == wish["id"])
    assert stored["status"] == "approved"
    assert stored["event_id"] == entry["event_id"]

    events = client.get(
        "/api/smoke/rack-lift/events",
        params={"run_code": RUN_CODE, "rod_no": R1C1},
        headers=headers,
    ).json()
    assert len(events) == 1
    event = events[0]
    assert event["path"] == "yi"
    assert event["wish_id"] == wish["id"]
    assert event["from_level"] == 0
    assert event["to_level"] == 1
    assert event["plate_token"]
