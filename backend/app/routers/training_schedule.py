"""演练排班导入、演练占用联和通知的接口。

这些路由必须先于通用资源路由注册，否则 `/api/training/imports` 会被
`/api/{module}/{entry_id}` 抢走（entry_id 要求是整数，会直接 422）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.services import training_schedule as schedule
from app.store import store

router = APIRouter(prefix="/api", tags=["演练排班导入"])


class SubmitPayload(BaseModel):
    actor: str = "演练管理员"


class BookingActionPayload(BaseModel):
    action: str
    remark: str = ""
    actor: str = "演练管理员"
    # 改期时使用
    new_date: str | None = None
    new_start: str | None = None
    new_end: str | None = None
    reason: str | None = None


class NoticeSendPayload(BaseModel):
    base: str = "演练场地"


class VehiclePayload(BaseModel):
    vehicle_no: str = ""


@router.get("/training/schedule-template")
def download_template() -> StreamingResponse:
    return StreamingResponse(
        iter([schedule.template_csv()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="training_schedule_template.csv"'},
    )


# ---------- 导入 ----------

@router.post("/training/import")
async def import_schedule(
    file: UploadFile = File(..., description="排班文件（CSV/XLSX）"),
    schedule_no: str | None = Form(default=None, description="续传时沿用原排班号"),
    resume: bool = Form(default=True),
    actor: str = Form(default="演练管理员"),
) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传文件为空")
    result = schedule.import_schedule(
        file.filename or "schedule.csv", content,
        resume=resume, schedule_no=schedule_no, actor=actor,
    )
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@router.get("/training/imports")
def list_imports() -> dict[str, Any]:
    return {"items": schedule.list_batches()}


@router.get("/training/imports/{batch_id}")
def read_import(batch_id: int) -> dict[str, Any]:
    progress = schedule.batch_progress(batch_id)
    if progress is None:
        raise HTTPException(status_code=404, detail=f"导入批次 {batch_id} 不存在")
    return progress


@router.get("/training/imports/{batch_id}/continue")
def continue_import(batch_id: int) -> dict[str, Any]:
    result = schedule.continue_schedule(batch_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"导入批次 {batch_id} 不存在")
    return result


@router.post("/training/imports/{batch_id}/submit")
def submit_import(batch_id: int, payload: SubmitPayload) -> dict[str, Any]:
    result = schedule.submit_for_approval(batch_id, actor=payload.actor)
    return result


@router.get("/training/imports/{batch_id}/notices")
def import_notices(batch_id: int) -> dict[str, Any]:
    if schedule.batch_progress(batch_id) is None:
        raise HTTPException(status_code=404, detail=f"导入批次 {batch_id} 不存在")
    return {"items": schedule.notices_for_batch(batch_id)}


# ---------- 演练占用联 ----------

@router.get("/training/bookings")
def list_bookings(
    team: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    items = schedule.live_bookings(team) if status is None else [
        booking for booking in store.rows(schedule.BOOKING_TABLE)
        if booking.get("占用状态") == status and (team is None or booking.get("队伍名称") == team)
    ]
    return {"items": items}


@router.get("/training/bookings/{booking_id}")
def read_booking(booking_id: int) -> dict[str, Any]:
    booking = store.find(schedule.BOOKING_TABLE, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail=f"演练占用联 {booking_id} 不存在")
    return booking


@router.get("/training/bookings/{booking_id}/execution")
def booking_execution(booking_id: int) -> dict[str, Any]:
    view = schedule.booking_execution_view(booking_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"演练占用联 {booking_id} 不存在")
    return view


@router.post("/training/bookings/{booking_id}/actions")
def booking_action(booking_id: int, payload: BookingActionPayload) -> dict[str, Any]:
    action = payload.action.strip()
    if action == "办理改期":
        if not payload.new_date or not payload.new_start or not payload.new_end:
            raise HTTPException(status_code=400, detail="改期须给出新日期、开始时间和结束时间")
        booking, message = schedule.reschedule_booking(
            booking_id,
            new_date=payload.new_date,
            new_start=payload.new_start,
            new_end=payload.new_end,
            reason=payload.reason or payload.remark,
            actor=payload.actor,
        )
    else:
        booking, message = schedule.change_booking_status(
            booking_id, action, remark=payload.remark, actor=payload.actor)
    if booking is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "booking": booking}


# ---------- 队伍调度读取占用联 ----------

@router.get("/team_deploy/booking-options")
def booking_options(
    team: str | None = Query(default=None),
    deploy_id: int | None = Query(default=None),
) -> dict[str, Any]:
    result = schedule.dispatch_options(team, deploy_id)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


# ---------- 通知与车辆 ----------

@router.get("/training/notices/{notice_id}/execution")
def notice_execution(notice_id: int) -> dict[str, Any]:
    view = schedule.notice_sendability(notice_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"通知 {notice_id} 不存在")
    return view


@router.post("/training/notices/{notice_id}/send")
def send_notice(notice_id: int, payload: NoticeSendPayload) -> dict[str, Any]:
    result = schedule.send_notice(notice_id, base=payload.base)
    if result is None:
        raise HTTPException(status_code=404, detail=f"通知 {notice_id} 不存在")
    return result


@router.post("/training/rows/{row_id}/dispatch-vehicle")
def dispatch_vehicle(row_id: int, payload: VehiclePayload) -> dict[str, Any]:
    result = schedule.dispatch_vehicle(row_id, vehicle_no=payload.vehicle_no)
    if result is None:
        raise HTTPException(status_code=404, detail=f"导入行 {row_id} 不存在")
    return result
