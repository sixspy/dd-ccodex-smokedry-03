"""sm_f03 挂杆升降工作流路由：甲整笔 / 乙影子匣 / 争用顶档与台账读口。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.smokehouse.auth import user_dep
from backend.smokehouse.lookup import Missing
from backend.smokehouse.racklift import service as rack

router = APIRouter(prefix="/api/smoke/rack-lift", tags=["sm_f03-挂杆升降"])


class JiaCommitIn(BaseModel):
    run_code: str
    rod_no: str
    review_passed: bool = True
    load_kg: float | None = None
    to_level: int | None = None
    txn_id: str | None = None


class WishIn(BaseModel):
    run_code: str
    rod_no: str
    reason: str | None = None


class ApproveIn(BaseModel):
    review_passed: bool = True


class BumpIn(BaseModel):
    run_code: str
    rod_no: str
    txn_id: str | None = None


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Missing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except rack.RackBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except rack.RackConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/jia/commit")
def jia_commit(body: JiaCommitIn, user: dict = Depends(user_dep)):
    """甲路径：复核结论与挂架高度同事务整笔；未复核/空载重整笔退回。"""
    return _call(
        rack.commit_jia,
        body.run_code,
        body.rod_no,
        operator=user["display_name"],
        review_passed=body.review_passed,
        load_kg=body.load_kg,
        to_level=body.to_level,
        txn_id=body.txn_id,
    )


@router.post("/yi/wish")
def yi_wish(body: WishIn, user: dict = Depends(user_dep)):
    """乙路径第一步：升架愿望记入影子匣，正式高度不动。"""
    return _call(
        rack.create_wish,
        body.run_code,
        body.rod_no,
        operator=user["display_name"],
        reason=body.reason,
    )


@router.post("/yi/wishes/{wish_id}/approve")
def yi_approve(wish_id: int, body: ApproveIn, user: dict = Depends(user_dep)):
    """乙路径第二步：复核通过后原子升正（与甲共用唯一落库核心与互斥牌）。"""
    return _call(
        rack.approve_wish,
        wish_id,
        operator=user["display_name"],
        review_passed=body.review_passed,
    )


@router.post("/bump")
def bump(body: BumpIn, user: dict = Depends(user_dep)):
    """争用顶档：已复核有载重的杆在互斥牌保护下相邻升一档。"""
    return _call(
        rack.commit_bump,
        body.run_code,
        body.rod_no,
        operator=user["display_name"],
        txn_id=body.txn_id,
    )


@router.get("/wishes")
def wishes(run_code: str | None = None, _user: dict = Depends(user_dep)):
    return _call(rack.list_wishes, run_code)


@router.get("/events")
def events(
    run_code: str | None = None,
    rod_no: str | None = None,
    _user: dict = Depends(user_dep),
):
    return _call(rack.list_events, run_code, rod_no)


@router.get("/plates")
def plates(_user: dict = Depends(user_dep)):
    return _call(rack.list_plates)
