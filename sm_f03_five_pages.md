# smokedry-03 · 挂杆载重未复核禁升降挂架 —— 五页走查与红/绿记录

> 编号 **smokedry-03**。场景：东厢樟木房 `DH-1`、种子房次 `R-2401`、杆 `R3C2`
> （第 3 排＝下层）在 `fixtures/unreviewed_rods.json` 中**未复核**，且
> `fixtures/hangs.json` 里 R-2401 没有 R3C2 的挂坯——**载重栏空着**，
> 正确状态下挂架必须停在 **平置（rack_level=0）**，不得被写成半升。

主链路定案：**挂杆载重未复核禁升降挂架**。

- 甲路径：复核结论与挂架高度放进**同一事务的整笔**；复核不通过或载重空桩，
  **整笔退回**，复核账、升架台账一笔不落，挂杆册档位平置。
- 乙路径：升架愿望先记入**影子匣** `rack_raise_wishes`；复核通过后由同一提交
  核心**原子升正**；升正前正式高度 `hang_rods.rack_level` 不动。
- 正确性口径：升架只承认**一种落库**——`rack_lift_events` 台账 +
  `hang_rods.rack_level` 条件更新，经 `rack_lift_plates` 互斥牌串行；
  甲/乙/bump 三路共用 `racklift.service._commit_lift`，不得混用。
  落库只增不改、`txn_id` 幂等，当日说定不许反口（只许相邻升档 0→1→2）。

---

## 五页旅程（顺序即任务指定顺序）

走查脚本：`walk_sm_f03_pages.py`（纯标准库 HTTP，可对任意基址运行；
`--read-only` 只走读）。实测命令：

```bash
SMOKE_DB=/tmp/sm_f03_verify.sqlite .venv/bin/uvicorn \
  backend.smokehouse.app:app --host 127.0.0.1 --port 14111 &
.venv/bin/python walk_sm_f03_pages.py --base-url http://127.0.0.1:14111
```

### 第一页 · 载重侧格的挂杆热力（起笔）

- `GET /` 放出 `frontend/index.html`（标题「烟熏干制房」）；
  `/js/rod_heat.js`、`/js/heat_color.js`、`/css/smoke.css` 均 200。
- 匿名 `GET /api/smoke/kiln-runs/R-2401/hang-rods` → **401**，热力数据在工号
  会话之后才给。
- 登录后读到 R3C2 侧格：`load_reviewed=false`、`rack_level=0 / rack_name=平置`、
  `occupied=false`、`wet_kg=0`、`heat=6.0`（空杆固定暗底，见
  `calc.heat_score`），单元格带 `bad` 红框（`!cell.load_reviewed`）。

### 第二页 · 工号页登录

- `GET /js/login_view.js` 在位，表单默认工号 `smoke01`。
- `POST /api/smoke/session/enter`（`smoke01 / smoke01`）→ 200，
  `焦樟 · 当班熏工 · 当班房 DH-1`，拿到 Bearer token；口令仍以
  `sha256(pepper:password)` 摘要入库（既有 `test_password_is_hashed` 守住）。

### 第三页 · 房次曲线台（曲线册旁的热力涂色）

- `GET /api/smoke/kiln-runs/R-2401`：`腊后-17 · 一段熏`，`kiln_note=门磁扣已合 ·
  出烟阀闭合 · 清灰未完成`，抽湿牌 `DH-DEHU-1` 被 R-2401 持有。
- `GET .../curves`：末点 `2026-04-11T09:40:00` 烟密度 **19** / 湿度 **43**；
  1 处 40 分钟断点（recipe 中 null 节拍），断点只读不填平。
- 曲线台底部 `curve_desk.js` 的 `heat-strip` 涂色带与挂杆热力页
  `rod_heat.js` 读的是**同一份** `grid()` 载荷（`hang_rods` 册），按
  `heatColor(cell.heat)` 上色、点格 `pick` 跳热力页。
- 乙路动作实证：对 R3C2 `POST /rack-lift/yi/wish` → `wish_id=1 pending`；
  再读 grid，R3C2 仍是 **平置 / heat=6.0**（失败测乙要抓的「架还在平置」）。
  随后 `POST /yi/wishes/1/approve`（review_passed=true）→
  `committed=false, outcome=load_empty`：
  「R3C2 载重栏为空（无在挂湿重），载重空桩作废……整笔退回，档位平置」，
  愿望保持 `pending`。

### 第四页 · 风味抽检

- `GET /js/flavor_board.js` 在位；`GET .../flavor-draws/R-2401`：
  - `F-2401-1`（R1C1，已回样）：`待判定`，评语含「樟木甜香明显……」；
  - `F-2401-2`（R2C1，未回样）：`待回样`，`lines=["样未回，先不评语"]`，
    `pending_return=1`。

### 第五页 · 上层格子的挂杆热力（收笔）

- grid 中 `row_ix=1` 即 `ROW_NAMES[1]=上层`；上层格 **R1C1**
  （坯-A，origin DH-1，12.5kg，种子已复核）动作前：`rack_level=0 平置`、
  `heat=66.6 中热`。
- `POST /api/smoke/rack-lift/bump`（互斥牌保护下相邻顶档）→
  `committed=true`：**平置 → 半升（0→1）**，事件带 `plate_token`。
- 重读 grid：R1C1 `rack_name=半升`，而 **heat 仍为 66.6**——热力涂色只随
  载重/停留/烟密度/湿度（`heat_score`），升架不改涂色分；档位由
  `rack_level/rack_name` 单独表达。
- `GET /rack-lift/events?run_code=R-2401&rod_no=R1C1` 有 1 笔 `bump 0→1`；
  `GET /rack-lift/plates` 无 R1C1 残留（牌已归还）。
- 终态对照：问题杆 R3C2 全程 **平置**，从未被写成半升。

走查脚本结果：**全部 ✅，退出码 0**（日志 `/tmp/sm_f03_walk.log`）。

---

## 三个指定测试：先见红，后转绿

| 文件 | 抓的假绿层 | 红盘（实现前） | 绿盘（实现后） |
| --- | --- | --- | --- |
| `tests/sm_f03_load_jia.py`（5 例） | 载重空桩 / 甲整笔事务 | 4 个新契约用例 FAILED（新端点被静态挂载兜成 405），夹具复现例 PASSED | 5 passed |
| `tests/sm_f03_heat_yi.py`（4 例） | 挂杆册 / 曲线册旁热力涂色 / 乙影子匣 | 3 个用例 FAILED（405），静态接线例 PASSED | 4 passed |
| `tests/sm_f03_raise_duo.py`（3 例） | 互斥牌 / 并发争用 | 占牌用例 `ModuleNotFoundError: racklift`、HTTP 竞速 405 FAILED；脚本 `--help` 例 PASSED | 3 passed |

红盘总览（`/tmp/sm_f03_red.log`）：**9 failed, 3 passed**。
按纪律「见红后才准改，禁止跳过」——红盘确认后才写实现；没有为了变绿去改
既有 13 个测试或弱化断言。

最终：

```text
pytest tests/sm_f03_load_jia.py tests/sm_f03_heat_yi.py tests/sm_f03_raise_duo.py
# 12 passed
pytest
# 25 passed（既有 13：test_calc 4 + test_cuts 4 + test_mainline 5，原样全绿）
```

`pytest.ini` 增加 `python_files = test_*.py *_test.py sm_f03_*.py`，使简报
指定的 `sm_f03_*.py` 命名在裸 `pytest` 下也被收集（显式传路径本就可跑）。

### 三红不得单点救齐的落实

- 只改 `gates/rod_load_review.py` 的入口判断（半修）过不了另外两层：
  - **挂杆册层**：测试直接读 `hang_rods.rack_level/load_reviewed` 与 grid
    同源 JSON、以及复核账/台账行数——门禁返回什么文案都不算数；
  - **互斥牌层**：`test_plate_token_denies_second_holder` 持牌不放时第二路
    必须 `RackBusy`，且 `test_two_concurrent_bumps_keep_one_consistent_chain`
    用真实 uvicorn + 线程屏障双发，断言 `(from,to)` 不重复、档位链连续、
    杆册档位等于台账最高档、牌面清空。
- 实现按任务给的通读链落码：载重空桩门禁（`racklift/service.py`）→
  挂杆册（`hang_rods` 表条件更新 + `hang_rods.grid` 读）→ 房次册
  （`lookup.require_run` / `kiln_runs` 血缘）→ 互斥牌
  （`rack_lift_plates` 原子认领 + `rack_lift_token_log` 流水）。

---

## 并发双请求脚本实测

`bump_sm_f03_rack.py`（仓库根，可执行，纯标准库；线程 `Barrier(2)` 对齐
同时发两个 POST）。

1. **种子原状态打 R3C2**（未复核 + 载重空），对 14111 实服务：
   两路均 HTTP 200 `outcome=load_empty`、`committed=false`；
   挂杆册 `rack_level=0（平置） heat=6.0`；`rack_lift_events` R3C2 **0 笔**；
   牌面无残留。日志 `/tmp/sm_f03_bump_seed.log`。
2. **`--prepare-db` 布置合格争用现场**（直接把服务所用 SQLite 的 R3C2 置为
   有 10.5kg 在挂、`load_reviewed=1、rack_level=0`）后双发：
   两路都在互斥牌 + `BEGIN IMMEDIATE` + 条件更新 + 唯一约束下串行提交，
   台账留下连续链 **`bump 0→1`（半升，token fc45…）** 与
   **`bump 1→2`（升满，token ef24…）**，无重复 `(from,to)`；
   杆册终态 `rack_level=2（升满）`，牌全部归还。日志 `/tmp/sm_f03_bump_duo.log`。
   确定性的「持牌第二路必被 409/RackBusy 拒」由
   `test_plate_token_denies_second_holder` 钉死（HTTP 映射 409）。

对 docker compose 口（宿主 14113 → 容器 14111）：

```bash
python3 bump_sm_f03_rack.py --base-url http://127.0.0.1:14113
```

---

## 代码与接口清单

新增：

- `tests/sm_f03_load_jia.py`、`tests/sm_f03_heat_yi.py`、
  `tests/sm_f03_raise_duo.py` —— 三个指定测试（12 例）。
- `bump_sm_f03_rack.py` —— 并发双请求脚本（`--base-url/--mode bump|jia/--prepare-db`）。
- `walk_sm_f03_pages.py` —— 五页走查脚本。
- `backend/smokehouse/racklift/__init__.py`、
  `backend/smokehouse/racklift/service.py` —— 门禁、互斥牌、唯一提交核心、
  甲/乙/bump 入口与台账读口。
- `backend/smokehouse/routes_rack_lift.py` —— 路由
  `/api/smoke/rack-lift/...`（全部需工号 Bearer）：
  - `POST /jia/commit`（甲整笔：`run_code, rod_no, review_passed, load_kg?, to_level?, txn_id?`）
  - `POST /yi/wish`（乙·记愿望）
  - `POST /yi/wishes/{id}/approve`（乙·复核原子升正）
  - `POST /bump`（争用顶档）
  - `GET /wishes`、`GET /events`、`GET /plates`
- 前端：`frontend/js/rod_heat.js` 新增 sm_f03 工作流面板（甲/乙愿望/批准/
  互斥顶档 + 待批愿望 chips），`frontend/js/shell.js` 加载愿望匣并处理
  `rack-action`（动作后重载五页同源数据并回显 message），
  `frontend/css/smoke.css` 增补面板样式（含移动端）。

修改（语义）：

- `backend/smokehouse/db.py`：SCHEMA 增 5 张表
  `rod_load_reviews`、`rack_raise_wishes`、`rack_lift_events`
  （`UNIQUE(txn_id)`、`UNIQUE(room,rod,from,to)`）、
  `rack_lift_plates`（一杆一牌 PK）、`rack_lift_token_log` 及索引；
  `connect()` 增 `busy_timeout=8000` 与 `timeout=15`。
- `backend/smokehouse/app.py`：挂载 `rack_lift_router`。
- `pytest.ini`：收集 `sm_f03_*.py`。

未触碰既有 15 切口空桩契约：原 `POST /api/smoke/gates/rod-load/raise-rack`
仍是只回待写的空桩（`tests/test_cuts.py::test_cuts_stay_pending` 原样通过，
其 R3C2 用例仍断言「载重未复核」文案与全库快照不变）。新工作流在独立的
`/api/smoke/rack-lift` 面与新表上落库，两套 URL 不混用；升架落库口径只有
`rack_lift_events` 一种。

## 本机复现

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest tests/sm_f03_load_jia.py \
  tests/sm_f03_heat_yi.py tests/sm_f03_raise_duo.py -v   # 12 passed
.venv/bin/python -m pytest                               # 25 passed

SMOKE_DB=/tmp/sm_f03_verify.sqlite .venv/bin/uvicorn \
  backend.smokehouse.app:app --host 127.0.0.1 --port 14111
.venv/bin/python walk_sm_f03_pages.py
.venv/bin/python bump_sm_f03_rack.py
```

> 备注：本工作区预置文件为 CRLF 行尾、git HEAD blob 为 LF，故
> `git status` 对未触碰文件也显示整文件 modified（忽略 CR 后语义改动仅
> 上述 6 个跟踪文件 + 7 个新增条目）；不影响 Python/Node 运行与测试。
> 依赖装在仓库内 `.venv/`（已被 `.gitignore` 忽略），系统 Python 3.11
> 原本无 fastapi/pytest。
