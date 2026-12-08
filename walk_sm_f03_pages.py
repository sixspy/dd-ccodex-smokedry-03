#!/usr/bin/env python3
"""sm_f03 · 五页走查：载重侧格挂杆热力 → 工号页登录 → 房次曲线台
→ 风味抽检 → 上层格子挂杆热力。

对运行中的服务按简报顺序走一遍真实 HTTP 链路，每一页都带断言和中文证据。
默认会做两处符合口径的动作：在 R3C2 记一条乙路径愿望（只入影子匣，不动
正式高度）并尝试批准（空载重被退回）；最后在上层格子 R1C1 合法顶一档，
收在「半升」的挂杆热力上。加 --read-only 则只走读接口。

用法：
  python3 walk_sm_f03_pages.py --base-url http://127.0.0.1:14111
  python3 walk_sm_f03_pages.py --base-url http://127.0.0.1:14113 --read-only
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

BASE_DEFAULT = os.environ.get("SMOKE_BASE_URL", "http://127.0.0.1:14111")
RUN = "R-2401"
R3C2 = "R3C2"   # 载重侧格：未复核 + 载重空
R1C1 = "R1C1"   # 上层格子：种子已复核、挂坯-A 12.5kg


class StopFailure(RuntimeError):
    pass


def call(base: str, method: str, path: str, *, token: str | None = None,
         body: dict | None = None, expect: int | set[int] | None = None):
    url = base.rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        payload = {"raw": raw}
    if expect is not None and status not in (expect if isinstance(expect, set) else {expect}):
        raise StopFailure(f"{method} {path} 期望 {expect}，实得 {status}：{payload}")
    return status, payload


def line(title: str, ok: bool, detail: str) -> None:
    mark = "✅" if ok else "❌"
    print(f"{mark} {title}：{detail}")
    if not ok:
        raise StopFailure(title)


def main() -> int:
    parser = argparse.ArgumentParser(description="sm_f03 五页走查")
    parser.add_argument("--base-url", default=BASE_DEFAULT)
    parser.add_argument("--user", default="smoke01")
    parser.add_argument("--password", default="smoke01")
    parser.add_argument("--read-only", action="store_true", help="只走读，不记愿望不升档")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    print(f"=== sm_f03 五页走查 · {base} · read_only={args.read_only} ===")

    # ---- 第一页：载重侧格的挂杆热力（起笔） --------------------------------
    print("\n【第一页】载重侧格的挂杆热力（起笔：东厢 DH-1 · R-2401 · R3C2）")
    _, index = call(base, "GET", "/", expect=200)
    index_html = urllib.request.urlopen(base + "/", timeout=10).read().decode("utf-8")
    line("入口页", "烟熏干制房" in index_html, "index.html 由静态服务放出")
    for asset in ("/js/rod_heat.js", "/js/heat_color.js", "/css/smoke.css"):
        status, _ = call(base, "GET", asset, expect=200)
        line(f"热力资产 {asset}", status == 200, "挂杆热力页与涂色函数可载")
    status, anonymous = call(base, "GET", f"/api/smoke/kiln-runs/{RUN}/hang-rods")
    line("热力数据需工号会话", status == 401, f"匿名读挂杆册被挡（HTTP {status}），顺势进入工号页")

    # ---- 第二页：工号页登录 ------------------------------------------------
    print("\n【第二页】工号页登录（smoke01）")
    _, login_js = call(base, "GET", "/js/login_view.js", expect=200)
    line("登录页组件", "工号" in login_js.get("raw", ""), "login_view.js 含工号登录表单")
    status, profile = call(
        base, "POST", "/api/smoke/session/enter",
        body={"username": args.user, "password": args.password}, expect=200,
    )
    token = profile["token"]
    line("工号登录", profile.get("display_name") == "焦樟",
         f"{profile.get('username')} / {profile.get('display_name')} / {profile.get('role_name')} / 当班房 {profile.get('home_room')}")

    # ---- 第三页：房次曲线台（曲线册旁的热力涂色带） -------------------------
    print("\n【第三页】房次曲线台（R-2401 腊后-17 · 东厢樟木房）")
    _, detail = call(base, "GET", f"/api/smoke/kiln-runs/{RUN}", token=token, expect=200)
    line("房次册", detail["room_name"] == "东厢樟木房" and detail["phase"] == "一段熏",
         f"{detail['run_code']} {detail['batch_label']} {detail['phase']} · {detail['kiln_note']}")
    _, curves = call(base, "GET", f"/api/smoke/kiln-runs/{RUN}/curves", token=token, expect=200)
    last = curves["points"][-1]
    line("双曲线末点", last["sampled_at"] == "2026-04-11T09:40:00"
         and last["density"] == 19 and last["humidity"] == 43,
         f"烟密度 {last['density']} / 湿度 {last['humidity']} @ {last['sampled_at']}；断点 {len(curves['gaps'])} 处")
    _, grid = call(base, "GET", f"/api/smoke/kiln-runs/{RUN}/hang-rods", token=token, expect=200)
    r3c2 = next(c for c in grid["cells"] if c["rod_no"] == R3C2)
    line("曲线册旁热力格 R3C2（走查前）",
         r3c2["load_reviewed"] is False and r3c2["rack_level"] == 0
         and r3c2["rack_name"] == "平置" and r3c2["heat"] == 6.0,
         f"caption={r3c2['caption']}，涂色分 heat={r3c2['heat']}，挂架={r3c2['rack_name']}")

    if not args.read_only:
        # 乙路：愿望入影子匣 —— 曲线台旁色带同源数据必须仍读平置
        _, wish_body = call(base, "POST", "/api/smoke/rack-lift/yi/wish", token=token,
                            body={"run_code": RUN, "rod_no": R3C2,
                                  "reason": "五页走查：R3C2 升架愿望（影子匣）"}, expect=200)
        wish_id = wish_body["wish"]["id"]
        line("乙·愿望入影子匣", wish_body["outcome"] == "wish_recorded"
             and wish_body["wish"]["status"] == "pending", f"wish_id={wish_id}")
        _, grid2 = call(base, "GET", f"/api/smoke/kiln-runs/{RUN}/hang-rods", token=token, expect=200)
        r3c2_after_wish = next(c for c in grid2["cells"] if c["rod_no"] == R3C2)
        line("乙·记愿望后架还在平置（失败测乙口径）",
             r3c2_after_wish["rack_level"] == 0 and r3c2_after_wish["rack_name"] == "平置"
             and r3c2_after_wish["heat"] == 6.0,
             f"rack_level={r3c2_after_wish['rack_level']} rack_name={r3c2_after_wish['rack_name']} heat={r3c2_after_wish['heat']}")
        _, approve_body = call(
            base, "POST", f"/api/smoke/rack-lift/yi/wishes/{wish_id}/approve", token=token,
            body={"review_passed": True}, expect=200)
        line("乙·空载重批准被整笔退回", approve_body["committed"] is False
             and approve_body["outcome"] == "load_empty", approve_body["message"])

    # ---- 第四页：风味抽检 ---------------------------------------------------
    print("\n【第四页】风味抽检（R-2401）")
    _, flavor_js = call(base, "GET", "/js/flavor_board.js", expect=200)
    line("风味页组件", "flavor-page" in flavor_js.get("raw", ""), "flavor_board.js 在位")
    _, flavor = call(base, "GET", f"/api/smoke/kiln-runs/{RUN}/flavor-draws", token=token, expect=200)
    f1 = next(d for d in flavor["draws"] if d["sample_code"] == "F-2401-1")
    f2 = next(d for d in flavor["draws"] if d["sample_code"] == "F-2401-2")
    line("风味条 F-2401-1", f1["verdict"] == "待判定" and any("樟木甜香" in x for x in f1["lines"]),
         "；".join(f1["lines"]))
    line("风味条 F-2401-2", f2["verdict"] == "待回样" and flavor["pending_return"] == 1,
         f"未回样 {f2['sample_code']}：{'；'.join(f2['lines'])}")

    # ---- 第五页：上层格子的挂杆热力（收笔） ---------------------------------
    print("\n【第五页】上层格子的挂杆热力（收笔：row_name=上层 的 R1C1）")
    _, grid3 = call(base, "GET", f"/api/smoke/kiln-runs/{RUN}/hang-rods", token=token, expect=200)
    upper = [c for c in grid3["cells"] if c["row_ix"] == 1]
    r1c1 = next(c for c in upper if c["rod_no"] == R1C1)
    line("上层格子 R1C1（动作前）",
         r1c1["row_name"] == "上层" and r1c1["load_reviewed"] is True
         and r1c1["occupied"] is True and r1c1["rack_level"] == 0,
         f"{r1c1['rod_no']} {r1c1['caption']} 在挂 {r1c1['wet_kg']}kg，挂架 {r1c1['rack_name']}，heat={r1c1['heat']}")

    if not args.read_only:
        status, bump = call(base, "POST", "/api/smoke/rack-lift/bump", token=token,
                            body={"run_code": RUN, "rod_no": R1C1}, expect={200, 409})
        if status == 409:
            line("上层 R1C1 顶档遇互斥牌", False, f"HTTP 409 {bump.get('detail')}（可重试）")
        else:
            line("上层 R1C1 合法顶一档", bump["committed"] is True and bump["entry"]["to_level"] == 1,
                 bump["message"])
        _, grid4 = call(base, "GET", f"/api/smoke/kiln-runs/{RUN}/hang-rods", token=token, expect=200)
        r1c1_after = next(c for c in grid4["cells"] if c["rod_no"] == R1C1)
        line("收笔热力格读到半升", r1c1_after["rack_level"] == 1 and r1c1_after["rack_name"] == "半升",
             f"R1C1 挂架={r1c1_after['rack_name']}（heat 仍为 {r1c1_after['heat']}，涂色随载重不随档）")
        _, events = call(base, "GET", f"/api/smoke/rack-lift/events?run_code={RUN}&rod_no={R1C1}",
                         token=token, expect=200)
        line("唯一升架台账", len(events) >= 1 and events[-1]["to_level"] == 1
             and bool(events[-1]["plate_token"]),
             "；".join(f"{e['path']} {e['from_level']}→{e['to_level']} token={e['plate_token'][:8]}" for e in events))
        _, plates = call(base, "GET", "/api/smoke/rack-lift/plates", token=token, expect=200)
        line("互斥牌已归还", not any(p["rod_no"] == R1C1 for p in plates), "R1C1 牌面无残留")

    # 终态对照：问题杆 R3C2 始终平置
    _, gridf = call(base, "GET", f"/api/smoke/kiln-runs/{RUN}/hang-rods", token=token, expect=200)
    r3c2f = next(c for c in gridf["cells"] if c["rod_no"] == R3C2)
    line("终态对照 R3C2 仍平置", r3c2f["rack_level"] == 0 and r3c2f["rack_name"] == "平置",
         "载重空桩杆没有被写成半升——主链路成立")

    print("\n=== 五页走查全部通过 ===")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except StopFailure as exc:
        print(f"\n走查中断：{exc}", file=sys.stderr)
        raise SystemExit(1)
    except urllib.error.URLError as exc:
        print(f"\n连不上服务：{exc}\n请先启动："
              f"SMOKE_DB=/tmp/sm_f03_verify.sqlite .venv/bin/uvicorn "
              f"backend.smokehouse.app:app --host 127.0.0.1 --port 14111",
              file=sys.stderr)
        raise SystemExit(2)
