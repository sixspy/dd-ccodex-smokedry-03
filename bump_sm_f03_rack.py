#!/usr/bin/env python3
"""sm_f03 · 并发双请求脚本：两路同时去顶 smokedry-03 这根杆。

目标杆：种子房次 R-2401（房 DH-1 东厢樟木房）的 R3C2。
默认对运行中的服务发两个并发 POST /api/smoke/rack-lift/bump，
线程用 Barrier 对齐同时发出，用来压互斥牌（见 tests/sm_f03_raise_duo.py）。

用法：
  # 对 docker compose 映射口（14113 -> 容器 14111）打种子原状态：
  python3 bump_sm_f03_rack.py --base-url http://127.0.0.1:14113

  # 本机 uvicorn 直跑 14111：
  SMOKE_DB=/tmp/sm_f03_verify.sqlite python3 bump_sm_f03_rack.py \
      --base-url http://127.0.0.1:14111 --prepare-db

  # 可选 --mode jia：改走甲路径整笔（复核结论+挂架高度同事务）。

--prepare-db 会在发请求前直接打开服务所用的 SQLite，把 R3C2 布成
「有真实在挂载重且载重已复核、档位平置」，专门让两路请求真正争用互斥牌。
对种子原状态（未复核 + 载重空）直接打，正确结果是两路都被主链路挡回、
挂架保持平置。
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUN_CODE = "R-2401"
ROOM_CODE = "DH-1"
ROD_NO = "R3C2"


def log(message: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] {message}", flush=True)


def http_request(base_url: str, method: str, path: str, *, token: str | None = None,
                 body: dict | None = None, timeout: float = 20.0) -> tuple[int, dict]:
    url = base_url.rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def login(base_url: str, username: str, password: str) -> str:
    status, payload = http_request(
        base_url, "POST", "/api/smoke/session/enter",
        body={"username": username, "password": password},
    )
    if status != 200 or "token" not in payload:
        raise SystemExit(f"登录失败 status={status} payload={payload}")
    log(f"工号 {username} 登录成功：{payload.get('display_name')} · {payload.get('role_name')}")
    return payload["token"]


def prepare_db(db_path: Path) -> None:
    """把 R3C2 布成有载重、已复核、平置的争用现场（幂等）。"""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        exists = conn.execute(
            "SELECT 1 FROM rod_hangs WHERE run_code=? AND rod_no=?",
            (RUN_CODE, ROD_NO),
        ).fetchone()
        if not exists:
            conn.execute(
                """
                INSERT INTO rod_hangs (
                  run_code, rod_no, blank_lot, origin_room, species,
                  wet_kg, pieces, hung_at
                ) VALUES (?, ?, '坯-争-脚本', ?, '腊肉', 10.5, 6, '2026-04-11T06:10:00')
                """,
                (RUN_CODE, ROD_NO, ROOM_CODE),
            )
        conn.execute(
            "UPDATE hang_rods SET load_reviewed = 1, rack_level = 0 "
            "WHERE room_code = ? AND rod_no = ?",
            (ROOM_CODE, ROD_NO),
        )
        conn.commit()
        log(f"已在 {db_path} 布置争用现场：{RUN_CODE}/{ROOM_CODE}/{ROD_NO} 有载重、已复核、平置")
    finally:
        conn.close()


def fire_double_bump(base_url: str, token: str, mode: str) -> list[dict]:
    barrier = threading.Barrier(2)
    results: list[dict] = []
    results_lock = threading.Lock()

    def worker(index: int) -> None:
        barrier.wait()
        if mode == "jia":
            path = "/api/smoke/rack-lift/jia/commit"
            body = {
                "run_code": RUN_CODE,
                "rod_no": ROD_NO,
                "review_passed": True,
                "load_kg": 10.5,
                "to_level": 1,
                "txn_id": f"bump-script-jia-{index}-{datetime.now().strftime('%H%M%S%f')}",
            }
        else:
            path = "/api/smoke/rack-lift/bump"
            body = {"run_code": RUN_CODE, "rod_no": ROD_NO}
        status, payload = http_request(base_url, "POST", path, token=token, body=body)
        with results_lock:
            results.append({"index": index, "status": status, "payload": payload})
        log(f"请求{index} 返回 HTTP {status}: {json.dumps(payload, ensure_ascii=False)[:400]}")

    threads = [threading.Thread(target=worker, args=(i,), name=f"bump-{i}") for i in range(2)]
    started = time_monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    elapsed = time_monotonic() - started
    log(f"双请求并发段结束，耗时 {elapsed:.3f}s，收到 {len(results)} 份响应")
    return results


def time_monotonic() -> float:
    import time

    return time.monotonic()


def show_rod_and_events(base_url: str, token: str) -> None:
    status, grid = http_request(
        base_url, "GET", f"/api/smoke/kiln-runs/{RUN_CODE}/hang-rods", token=token
    )
    if status == 200:
        cell = next((c for c in grid.get("cells", []) if c["rod_no"] == ROD_NO), None)
        if cell:
            log(
                f"挂杆册 {ROD_NO}：load_reviewed={cell['load_reviewed']} "
                f"rack_level={cell['rack_level']}（{cell['rack_name']}） "
                f"occupied={cell['occupied']} wet_kg={cell['wet_kg']} heat={cell['heat']} "
                f"caption={cell['caption']}"
            )
    status, events = http_request(
        base_url, "GET",
        f"/api/smoke/rack-lift/events?run_code={RUN_CODE}&rod_no={ROD_NO}",
        token=token,
    )
    if status == 200:
        log(f"升架台账 {ROD_NO} 共 {len(events)} 笔：")
        for event in events:
            log(
                f"  #{event['id']} txn={event['txn_id']} path={event['path']} "
                f"{event['from_level']}→{event['to_level']} token={event.get('plate_token')}"
            )
    status, plates = http_request(
        base_url, "GET", "/api/smoke/rack-lift/plates", token=token
    )
    if status == 200:
        held = [p for p in plates if p["rod_no"] == ROD_NO]
        log(f"互斥牌当前牌面 {ROD_NO}: {held if held else '无（已全部归还）'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="sm_f03 双请求并发顶 R3C2")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("SMOKE_BASE_URL", "http://127.0.0.1:14111"),
        help="服务地址，默认 $SMOKE_BASE_URL 或 http://127.0.0.1:14111（docker 映射口为 14113）",
    )
    parser.add_argument("--user", default="smoke01")
    parser.add_argument("--password", default="smoke01")
    parser.add_argument("--mode", choices=["bump", "jia"], default="bump",
                        help="bump=直接顶一档（要求杆已复核有载重）；jia=甲路径整笔")
    parser.add_argument(
        "--prepare-db",
        action="store_true",
        help="发请求前直接改写 SMOKE_DB（或 ./data/smokehouse.sqlite）布置争用现场",
    )
    args = parser.parse_args()

    db_raw = os.environ.get("SMOKE_DB")
    db_path = Path(db_raw) if db_raw else ROOT / "data" / "smokehouse.sqlite"
    if args.prepare_db:
        if not db_path.exists():
            raise SystemExit(
                f"--prepare-db 找不到数据库 {db_path}；请先启动服务灌种子，或用 SMOKE_DB 指定"
            )
        prepare_db(db_path)

    log(f"目标服务 {args.base_url}，杆 {RUN_CODE}/{ROOM_CODE}/{ROD_NO}，模式 {args.mode}")
    token = login(args.base_url, args.user, args.password)
    results = fire_double_bump(args.base_url, token, args.mode)
    show_rod_and_events(args.base_url, token)

    committed = [r for r in results if r["status"] == 200 and r["payload"].get("committed")]
    busy = [r for r in results if r["status"] == 409]
    rolled_back = [
        r for r in results
        if r["status"] == 200 and r["payload"].get("committed") is False
    ]
    if busy:
        log(f"争用结论：{len(busy)} 路被互斥牌挡回（HTTP 409），{len(committed)} 路落库")
    elif rolled_back:
        outcomes = [r["payload"].get("outcome") for r in rolled_back]
        log(f"主链路结论：{len(rolled_back)} 路被门禁整笔退回（outcome={outcomes}），挂杆册保持平置")
    else:
        log(f"争用结论：{len(committed)} 路提交成功（串行化各顶一档属正常链）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
