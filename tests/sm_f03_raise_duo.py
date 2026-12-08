"""sm_f03 · 争用失败测：两路同时升同一根杆，互斥牌必须只放一笔落库。

抓「互斥牌」这一层的假绿：只在载重空桩入口加判断的半修，挡不住两个并发
请求各自读到平置、各自写一档——于是同一根杆留下两条互相打架的升档记录
（「两档都留下」），挂杆册与升架台账不一致。

本文件三层钉死：
1. 互斥牌确定性占牌：一张牌被持有未放时，第二路提交必须被拒（RackBusy/409），
   且台账一笔不增；
2. 真实 HTTP 双请求竞速（uvicorn 起在临时端口，线程屏障同时发）：无论调度
   交错如何，升档链必须连续、(from,to) 不得重复、杆册档位等于台账最高档；
3. 仓库根的并发脚本 bump_sm_f03_rack.py 存在且 --help 可跑。
"""

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
RUN_CODE = "R-2401"
ROOM_CODE = "DH-1"
ROD_NO = "R3C2"


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


@pytest.fixture()
def live_server(tmp_path, monkeypatch):
    db_path = tmp_path / "sm_f03_duo.sqlite"
    monkeypatch.setenv("SMOKE_DB", str(db_path))

    import uvicorn
    from backend.smokehouse.app import create_app

    app = create_app()
    port = _free_port()
    config = uvicorn.Config(app=app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="sm-f03-uvicorn", daemon=True)
    thread.start()

    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 20
    last_error = None
    while time.time() < deadline:
        try:
            r = httpx.get(f"{base}/api/smoke/health", timeout=1.0)
            if r.status_code == 200 and r.json().get("ok") is True:
                break
        except Exception as exc:  # 服务器还没起来
            last_error = exc
        time.sleep(0.15)
    else:
        server.should_exit = True
        thread.join(timeout=5)
        raise RuntimeError(f"sm_f03 测试服务器未就绪：{last_error}")

    try:
        yield base
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _login(base: str) -> dict:
    r = httpx.post(
        f"{base}/api/smoke/session/enter",
        json={"username": "smoke01", "password": "smoke01"},
        timeout=10,
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _prepare_eligible_r3c2() -> None:
    """把 R3C2 布成「有真实载重且载重已复核、档位平置」，专测互斥层。"""
    from backend.smokehouse.db import connect

    conn = connect()
    try:
        conn.execute(
            """
            INSERT INTO rod_hangs (
              run_code, rod_no, blank_lot, origin_room, species,
              wet_kg, pieces, hung_at
            ) VALUES (?, ?, '坯-争-03', ?, '腊肉', 10.5, 6, '2026-04-11T06:10:00')
            """,
            (RUN_CODE, ROD_NO, ROOM_CODE),
        )
        conn.execute(
            "UPDATE hang_rods SET load_reviewed = 1, rack_level = 0 "
            "WHERE room_code = ? AND rod_no = ?",
            (ROOM_CODE, ROD_NO),
        )
        conn.commit()
    finally:
        conn.close()


def _events():
    from backend.smokehouse.db import connect

    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT id, txn_id, path, from_level, to_level, plate_token
            FROM rack_lift_events
            WHERE room_code = ? AND rod_no = ?
            ORDER BY id
            """,
            (ROOM_CODE, ROD_NO),
        ).fetchall()
        rod = conn.execute(
            "SELECT load_reviewed, rack_level FROM hang_rods "
            "WHERE room_code = ? AND rod_no = ?",
            (ROOM_CODE, ROD_NO),
        ).fetchone()
        plates = conn.execute(
            "SELECT token, txn_id, path FROM rack_lift_plates "
            "WHERE room_code = ? AND rod_no = ?",
            (ROOM_CODE, ROD_NO),
        ).fetchall()
        logs = conn.execute(
            "SELECT action, COUNT(*) AS c FROM rack_lift_token_log "
            "WHERE room_code = ? AND rod_no = ? GROUP BY action",
            (ROOM_CODE, ROD_NO),
        ).fetchall()
        return (
            [dict(row) for row in rows],
            dict(rod) if rod else None,
            [dict(row) for row in plates],
            {row["action"]: int(row["c"]) for row in logs},
        )
    finally:
        conn.close()


def test_plate_token_denies_second_holder(monkeypatch, tmp_path):
    """互斥牌确定性测试：牌在人手时，第二路升架被拒且不留档。"""
    monkeypatch.setenv("SMOKE_DB", str(tmp_path / "plate.sqlite"))
    from backend.smokehouse.app import bootstrap
    from backend.smokehouse.db import connect

    bootstrap()
    # 本用例专测互斥层：先把 R3C2 布成「有载重、已复核、平置」的合格现场
    conn = connect()
    try:
        conn.execute(
            """
            INSERT INTO rod_hangs (
              run_code, rod_no, blank_lot, origin_room, species,
              wet_kg, pieces, hung_at
            ) VALUES (?, ?, '坯-牌-03', ?, '腊肉', 10.5, 6, '2026-04-11T06:12:00')
            """,
            (RUN_CODE, ROD_NO, ROOM_CODE),
        )
        conn.execute(
            "UPDATE hang_rods SET load_reviewed = 1, rack_level = 0 "
            "WHERE room_code = ? AND rod_no = ?",
            (ROOM_CODE, ROD_NO),
        )
        conn.commit()
    finally:
        conn.close()

    from backend.smokehouse.racklift import service as rack

    plate = rack.acquire_plate(
        room_code=ROOM_CODE,
        rod_no=ROD_NO,
        txn_id="plate-hold-03",
        path="jia",
        operator="持牌测试",
    )
    assert plate["token"]

    try:
        with pytest.raises(rack.RackBusy):
            rack.commit_bump(RUN_CODE, ROD_NO, operator="第二路")
        events, rod, plates, _logs = _events()
        assert events == []
        assert rod["rack_level"] == 0
        assert len(plates) == 1  # 牌还在第一路手里
    finally:
        rack.release_plate(room_code=ROOM_CODE, rod_no=ROD_NO, token=plate["token"])

    # 牌归还后，同一根杆的升架可以落一笔，互斥链闭合
    result = rack.commit_bump(RUN_CODE, ROD_NO, operator="放牌后第一笔")
    assert result["committed"] is True, result
    assert result["entry"]["from_level"] == 0
    assert result["entry"]["to_level"] == 1
    events, rod, plates, logs = _events()
    assert len(events) == 1
    assert rod["rack_level"] == 1
    assert plates == []
    assert logs.get("claim", 0) >= 2  # 持牌那次 + 成功那次
    assert logs.get("release", 0) >= 1


def test_two_concurrent_bumps_keep_one_consistent_chain(live_server):
    """真实双请求竞速：两路同时顶 R3C2，不得两档打架都留下。"""
    base = live_server
    _prepare_eligible_r3c2()
    headers = _login(base)

    results: list[dict] = []
    barrier = threading.Barrier(2, timeout=15)

    def worker(index: int) -> None:
        client = httpx.Client(base_url=base, timeout=15.0)
        try:
            barrier.wait()
            resp = client.post(
                "/api/smoke/rack-lift/bump",
                headers=headers,
                json={"run_code": RUN_CODE, "rod_no": ROD_NO},
            )
            try:
                payload = resp.json()
            except Exception:
                payload = {"raw": resp.text}
            results.append({"index": index, "status": resp.status_code, "body": payload})
        finally:
            client.close()

    threads = [threading.Thread(target=worker, args=(i,), name=f"bump-{i}") for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "并发请求线程超时未结束"

    assert len(results) == 2, results
    for item in results:
        assert item["status"] in (200, 409), item
        if item["status"] == 409:
            assert "牌" in str(item["body"].get("detail", "")), item
        else:
            assert item["body"].get("committed") is True, item["body"]

    events, rod, plates, logs = _events()

    # 核心反假绿断言：同一 (from,to) 档不得留下两条（「两档都留下」）
    transitions = [(e["from_level"], e["to_level"]) for e in events]
    assert len(transitions) == len(set(transitions)), f"出现重复升档记录：{transitions}"
    assert events, "竞速后应当至少有一笔落库"

    # 档位链必须连续：0→1→2…，杆册当前档等于台账最高 to_level
    expected_chain = [(0, 1)]
    if len(events) == 2:
        expected_chain = [(0, 1), (1, 2)]
    assert transitions == expected_chain, transitions
    assert rod["rack_level"] == max(to for _f, to in transitions)

    # 每笔落库都挂着互斥牌 token，牌面最终清空（领用必归还）
    assert all(e["plate_token"] for e in events)
    assert plates == []
    assert logs.get("claim", 0) >= len(events)
    assert logs.get("release", 0) >= len(events)

    # HTTP 层返回的落库笔数与台账一致；409 只可能是抢牌失败者
    committed_http = [r for r in results if r["status"] == 200]
    assert len(committed_http) == len(events)
    assert len(results) - len(committed_http) <= 1


def test_bump_script_exists_and_help_runs():
    """并发双请求脚本 bump_sm_f03_rack.py 是本任务的交付物之一。"""
    script = ROOT / "bump_sm_f03_rack.py"
    assert script.exists(), "缺少 /workspace/bump_sm_f03_rack.py"
    compiled = subprocess.run(
        [sys.executable, "-m", "py_compile", str(script)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert compiled.returncode == 0, compiled.stderr
    help_run = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert help_run.returncode == 0, help_run.stderr
    assert "base-url" in help_run.stdout or "base_url" in help_run.stdout
