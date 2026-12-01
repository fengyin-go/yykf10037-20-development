"""演练排班导入、演练占用联与到场通知的领域逻辑。

业务流程
--------
1. **排班导入**：演练管理员上传 CSV/XLSX 排班文件，系统逐行核查
   参演队（是否在册、是否可执行）、时段（日期/起止是否可识别、先后是否合理）
   和科目（是否填写）。错误行不阻断其它行，保留原始行号作为来源说明。
2. **签发演练占用联**：通过核查且没有冲突的行立即入队，为参演队签发一张
   “演练占用联”（待审批）。队伍调度据此实际排班。
3. **审批生效**：审批时重新核对实战出动和其它占用联。实战优先——同队同时段
   已有可执行的实战安排时，演练占用联不生效；同一队伍同一时段也不允许
   同时持有两份可执行的演练占用。
4. **通知与变更**：通信组在占用联入队后即发出场地和到场通知；通知能否执行
   取决于占用联是否实际生效。改期会留下原被占用时刻和对应的实战单，
   并说明整场及已通知科目还能不能按原时段执行。

关键约束
--------
- 已确认的实战出动（调度状态“已出动”）始终可执行，导入和审批都不会改动它。
- 同一队伍同一时段不能同时持有可执行的实战安排和演练占用。
- 上传中断后以原排班号续传，已入队的行保持不动，不会重复入队。
- 人工登记的演练记录仍在 training 表中，演练管理列表照常可查。
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from typing import Any

from app.store import store

# ---------- 常量 ----------

BATCH_TABLE = "training_import_batch"
ROW_TABLE = "training_import_row"
BOOKING_TABLE = "training_booking"
NOTICE_TABLE = "training_notice"
CHANGE_TABLE = "training_booking_change"

ROW_STATUS = {"待核查", "已入队", "已驳回", "已改期"}
# 占用联会实际占住队伍时段的两种状态；“待审批”也算占位，避免重复签发。
OCCUPYING_STATUSES = {"待审批", "已生效"}
# 实战调度单在这些状态下视为“可执行的实战安排”。
LIVE_DEPLOY_STATUSES = {"草稿", "待确认", "已出动"}

COLUMN_ALIASES = {
    "排班号": ["排班号", "排班编号", "演练排班号", "schedule_no"],
    "演练主题": ["演练主题", "演练名称", "主题"],
    "演练日期": ["演练日期", "日期", "演练时间", "开始日期"],
    "开始时间": ["开始时间", "开始", "时段开始", "start_time", "start"],
    "结束时间": ["结束时间", "结束", "时段结束", "end_time", "end"],
    "队伍名称": ["队伍名称", "参演队", "参演队伍", "参演单位", "队伍", "team"],
    "科目": ["科目", "演练科目", "科目类型", "subject"],
    "场地": ["场地", "演练场地", "地点", "地址"],
    "负责人": ["负责人", "队长", "联系人"],
    "通知人员": ["通知人员", "已通知人员", "到场人员", "通知"],
    "备注说明": ["备注说明", "备注", "说明"],
}

REQUIRED_COLUMNS = ["排班号", "演练主题", "演练日期", "开始时间", "结束时间", "队伍名称", "科目"]

SUBJECT_ALIASES = {
    "通信搭建": ["通信搭建", "通信", "通信保障", "无线通信", "通联"],
    "搜救": ["搜救", "搜救演练", "人员搜救", "生命搜救", "搜索救援"],
}

SCHEDULE_NO_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{2,40}$")

TEMPLATE_COLUMNS = ["排班号", "演练主题", "演练日期", "开始时间", "结束时间",
                    "队伍名称", "科目", "场地", "负责人", "通知人员", "备注说明"]

TEMPLATE_ROWS = [
    ["PA-2026-1208", "冬季综合应急演练", "2026-12-08", "09:00", "12:00",
     "通信保障组", "通信搭建", "福州市晋安区演练场", "周文", "通信保障组值班员", "提前完成现场通信开通"],
    ["PA-2026-1208", "冬季综合应急演练", "2026-12-08", "09:00", "12:00",
     "福州市消防救援支队一队", "搜救", "福州市晋安区演练场", "陈志强", "一队值班员", "模拟建筑坍塌人员搜救"],
]


# ---------- 基础工具 ----------

def _next_id(table: str) -> int:
    rows = store.rows(table)
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _parse_date(value: str) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_time(value: str) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%H:%M", "%H:%M:%S", "%H点%M分"):
        try:
            return datetime.strptime(text, fmt).strftime("%H:%M")
        except ValueError:
            continue
    if text.isdigit() and len(text) in (3, 4):
        try:
            return datetime.strptime(text.zfill(4), "%H%M").strftime("%H:%M")
        except ValueError:
            return None
    return None


def _normalize_subject(value: str) -> str:
    text = str(value or "").strip()
    for canonical, aliases in SUBJECT_ALIASES.items():
        if text in aliases:
            return canonical
    return text


def _slot_key(date_text: str, start: str, end: str) -> str:
    return f"{date_text} {start}-{end}"


def _add_minutes(time_text: str, minutes: int) -> str:
    hour, minute = (int(part) for part in time_text.split(":"))
    total = hour * 60 + minute + minutes
    return f"{(total // 60) % 24:02d}:{total % 60:02d}"


def _overlaps(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return a_start < b_end and b_start < a_end


def deploy_status(deploy: dict[str, Any]) -> str:
    """调度单状态：手工登记时只填了通用的 status 字段也能识别。"""
    return str(deploy.get("调度状态") or deploy.get("status") or "")


# ---------- 文件读取 ----------

def read_schedule_file(filename: str, content: bytes) -> tuple[list[dict[str, str]], str | None]:
    lower = filename.casefold()
    if lower.endswith((".xlsx", ".xlsm")):
        return _read_xlsx(content)
    if lower.endswith((".csv", ".txt")):
        return _read_csv(content)
    return [], "仅支持 CSV 或 XLSX 格式的排班文件"


def _read_csv(content: bytes) -> tuple[list[dict[str, str]], str | None]:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        return [], "文件编码无法识别，请另存为 UTF-8 或 GBK 的 CSV"
    return _rows_from_matrix(list(csv.reader(io.StringIO(text))))


def _read_xlsx(content: bytes) -> tuple[list[dict[str, str]], str | None]:
    try:
        from openpyxl import load_workbook
    except ImportError:  # pragma: no cover - 可选依赖缺失时给出可读提示
        return [], "服务器缺少 XLSX 解析组件，请另存为 CSV 后上传"
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        return [], "XLSX 文件无法解析，请确认文件未损坏且不是加密文档"
    sheet = workbook.active
    matrix = [
        ["" if cell is None else str(cell) for cell in row]
        for row in sheet.iter_rows(values_only=True)
    ]
    workbook.close()
    return _rows_from_matrix(matrix)


def _rows_from_matrix(raw_rows: list[list[str]]) -> tuple[list[dict[str, str]], str | None]:
    if not raw_rows:
        return [], "文件为空，没有可导入的排班行"
    header = [str(cell or "").strip() for cell in raw_rows[0]]
    columns: dict[str, int] = {}
    for index, name in enumerate(header):
        for canonical, aliases in COLUMN_ALIASES.items():
            if name in aliases and canonical not in columns:
                columns[canonical] = index
    missing = [name for name in REQUIRED_COLUMNS if name not in columns]
    if missing:
        return [], f"表头缺少列：{'、'.join(missing)}"

    rows: list[dict[str, str]] = []
    for offset, raw in enumerate(raw_rows[1:], start=2):
        if not any(str(cell or "").strip() for cell in raw):
            continue
        values = {
            canonical: str(raw[index]).strip() if index < len(raw) and raw[index] is not None else ""
            for canonical, index in columns.items()
        }
        values["__row__"] = str(offset)
        rows.append(values)
    if not rows:
        return [], "表头存在但没有数据行"
    return rows, None


def template_csv() -> str:
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(TEMPLATE_COLUMNS)
    writer.writerows(TEMPLATE_ROWS)
    return output.getvalue()


# ---------- 时段与实战单 ----------

def parse_deploy_slot(deploy: dict[str, Any]) -> dict[str, str] | None:
    """实战调度单的出动时间形如 `2026-12-08 09:00`，也接受带结束时间的写法。"""
    text = str(deploy.get("出动时间") or "").strip()
    match = re.match(
        r"(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})\s+(\d{1,2}:\d{2})(?:\s*[-~至]\s*(\d{1,2}:\d{2}))?",
        text,
    )
    if not match:
        return None
    date_text = _parse_date(match.group(1))
    start = _parse_time(match.group(2))
    if not date_text or not start:
        return None
    end = _parse_time(match.group(3)) if match.group(3) else _add_minutes(start, 60)
    return {"演练日期": date_text, "开始时间": start, "结束时间": end}


def deploy_conflict(team: str, date_text: str, start: str, end: str) -> dict[str, Any] | None:
    """同队同时段可执行的实战安排；已出动优先返回。"""
    candidates: list[dict[str, Any]] = []
    for deploy in store.rows("team_deploy"):
        if deploy.get("队伍名称") != team:
            continue
        if deploy_status(deploy) not in LIVE_DEPLOY_STATUSES:
            continue
        slot = parse_deploy_slot(deploy)
        if slot is None or slot["演练日期"] != date_text:
            continue
        if _overlaps(start, end, slot["开始时间"], slot["结束时间"]):
            candidates.append(deploy)
    if not candidates:
        return None
    candidates.sort(key=lambda item: (
        0 if deploy_status(item) == "已出动" else 1, int(item.get("id", 0))))
    return candidates[0]


def _describe_deploy(deploy: dict[str, Any]) -> str:
    return (
        f"调度单{deploy.get('id')}（{deploy.get('队伍名称')}，"
        f"{deploy_status(deploy)}，{deploy.get('出动时间')}，{deploy.get('目标区域')}）"
    )


# ---------- 队伍名册与查询 ----------

def _team_lookup() -> dict[str, dict[str, Any]]:
    return {team.get("队伍名称"): team for team in store.rows("training_team")}


def find_batch(schedule_no: str) -> dict[str, Any] | None:
    for batch in store.rows(BATCH_TABLE):
        if batch.get("排班号") == schedule_no:
            return batch
    return None


def batch_of(row: dict[str, Any]) -> dict[str, Any]:
    batch = store.find(BATCH_TABLE, int(row.get("batch_id", 0)))
    return batch or {"id": row.get("batch_id"), "排班号": row.get("排班号", "")}


def batch_rows(batch_id: int) -> list[dict[str, Any]]:
    return [row for row in store.rows(ROW_TABLE) if row.get("batch_id") == batch_id]


def booking_for_row(row_id: int) -> dict[str, Any] | None:
    for booking in store.rows(BOOKING_TABLE):
        if booking.get("import_row_id") == row_id:
            return booking
    return None


def live_bookings(team: str | None = None) -> list[dict[str, Any]]:
    return [
        booking for booking in store.rows(BOOKING_TABLE)
        if booking.get("占用状态") in OCCUPYING_STATUSES
        and (team is None or booking.get("队伍名称") == team)
    ]


def _slot_bookings_of_team(team: str, date_text: str, start: str, end: str,
                           exclude_row_id: int | None = None) -> list[dict[str, Any]]:
    conflicts = []
    for booking in live_bookings(team):
        if exclude_row_id is not None and booking.get("import_row_id") == exclude_row_id:
            continue
        if booking.get("演练日期") != date_text:
            continue
        if _overlaps(start, end, booking.get("开始时间", ""), booking.get("结束时间", "")):
            conflicts.append(booking)
    return conflicts


# ---------- 通知 ----------

def notices_for_batch(batch_id: int) -> list[dict[str, Any]]:
    return [notice for notice in store.rows(NOTICE_TABLE) if notice.get("batch_id") == batch_id]


def notice_for_row(row_id: int) -> dict[str, Any] | None:
    for notice in store.rows(NOTICE_TABLE):
        if notice.get("import_row_id") == row_id:
            return notice
    return None


def _ensure_notice(row: dict[str, Any]) -> dict[str, Any] | None:
    """通信组为通信搭建科目发出场地和到场通知；其它科目不产生到场通知。"""
    if row.get("科目") != "通信搭建":
        return None
    if row.get("行状态") not in {"已入队", "已改期"}:
        return None
    existing = notice_for_row(int(row.get("id", 0)))
    notice = existing or {
        "id": _next_id(NOTICE_TABLE),
        "batch_id": row.get("batch_id"),
        "import_row_id": row.get("id"),
        "排班号": row.get("排班号"),
        "科目": row.get("科目"),
        "队伍名称": row.get("队伍名称"),
        "发出方": "通信保障组",
        "通知状态": "已发出",
    }
    if existing is None:
        store.rows(NOTICE_TABLE).append(notice)
    notice.update({
        "场地": row.get("场地") or "待场地确认",
        "通知人员": row.get("通知人员") or "待填写",
        "演练日期": row.get("演练日期"),
        "开始时间": row.get("开始时间"),
        "结束时间": row.get("结束时间"),
        "时段": row.get("时段"),
        "通知内容": (
            f"请于{row.get('演练日期')} {row.get('开始时间')}前到达"
            f"{row.get('场地') or '演练场地'}参加通信搭建"
        ),
    })
    if existing is None or notice.get("通知状态") == "已失效":
        notice["通知状态"] = "已发出"
        notice["发出时间"] = _now_text()
    return notice


def _invalidate_notice(row_id: int, reason: str) -> None:
    notice = notice_for_row(row_id)
    if notice is not None:
        notice["通知状态"] = "已失效"
        notice["通知内容"] = f"原通知失效：{reason}"


# ---------- 核查 ----------

def _check_row(values: dict[str, str]) -> tuple[dict[str, Any] | None, list[str], dict[str, str]]:
    """分别核查参演队、时段和科目。返回（规范化行, 错误列表, 核查结果）。"""
    errors: list[str] = []
    checks: dict[str, str] = {}

    schedule_no = values.get("排班号", "").strip()
    if not schedule_no:
        errors.append("排班号为空")
    elif not SCHEDULE_NO_PATTERN.match(schedule_no):
        errors.append("排班号只能包含字母、数字、下划线和短横线")

    theme = values.get("演练主题", "").strip()
    if not theme:
        errors.append("演练主题为空")

    date_text = _parse_date(values.get("演练日期", ""))
    start = _parse_time(values.get("开始时间", ""))
    end = _parse_time(values.get("结束时间", ""))
    slot_errors = []
    if not date_text:
        slot_errors.append(f"演练日期无法识别（{values.get('演练日期', '').strip() or '空'}）")
    if not start:
        slot_errors.append(f"开始时间无法识别（{values.get('开始时间', '').strip() or '空'}）")
    if not end:
        slot_errors.append(f"结束时间无法识别（{values.get('结束时间', '').strip() or '空'}）")
    if start and end and start >= end:
        slot_errors.append("开始时间必须早于结束时间")
    errors.extend(slot_errors)
    checks["时段"] = f"不通过：{'；'.join(slot_errors)}" if slot_errors else "通过"

    team_name = values.get("队伍名称", "").strip()
    team = _team_lookup().get(team_name)
    team_error = ""
    if not team_name:
        team_error = "参演队为空"
    elif team is None:
        team_error = f"参演队不在名册内（{team_name}）"
    elif not team.get("可执行"):
        team_error = f"参演队当前不可执行（{team_name}：{team.get('备注说明') or '未开放排班'}）"
    if team_error:
        errors.append(team_error)
        checks["参演队"] = f"不通过：{team_error}"
    else:
        checks["参演队"] = f"通过：{team.get('队伍类型')}，负责人{team.get('负责人')}"

    subject = _normalize_subject(values.get("科目", ""))
    if not subject:
        errors.append("科目为空")
        checks["科目"] = "不通过：科目为空"
    else:
        checks["科目"] = f"通过：{subject}"

    if errors:
        return None, errors, checks

    return {
        "排班号": schedule_no,
        "演练主题": theme,
        "演练日期": date_text,
        "开始时间": start,
        "结束时间": end,
        "时段": _slot_key(date_text, start, end),
        "队伍名称": team_name,
        "科目": subject,
        "场地": values.get("场地", "").strip(),
        "负责人": values.get("负责人", "").strip() or (team.get("负责人") if team else ""),
        "通知人员": values.get("通知人员", "").strip(),
        "备注说明": values.get("备注说明", "").strip(),
    }, [], checks


def _conflict_detail(row: dict[str, Any], exclude_row_id: int | None = None) -> tuple[bool, str, dict[str, Any] | None, list[dict[str, Any]]]:
    deploy = deploy_conflict(
        row["队伍名称"], row["演练日期"], row["开始时间"], row["结束时间"])
    bookings = _slot_bookings_of_team(
        row["队伍名称"], row["演练日期"], row["开始时间"], row["结束时间"],
        exclude_row_id=exclude_row_id)
    parts: list[str] = []
    if deploy is not None:
        parts.append(f"同队同时段已有实战出动：{_describe_deploy(deploy)}，实战优先")
    for booking in bookings:
        parts.append(
            f"同队同时段已持有演练占用联 {booking.get('占用编号')}（{booking.get('占用状态')}）")
    return bool(parts), "；".join(parts), deploy, bookings


# ---------- 导入 ----------

def _row_key(row: dict[str, Any]) -> tuple:
    return (row.get("队伍名称"), row.get("科目"), row.get("演练日期"),
            row.get("开始时间"), row.get("结束时间"))


def import_schedule(
    filename: str,
    content: bytes,
    *,
    schedule_no: str | None = None,
    resume: bool = True,
    actor: str = "演练管理员",
) -> dict[str, Any]:
    """导入排班文件；同一排班号默认续传，已入队的行不重复入队。"""
    parsed, error = read_schedule_file(filename, content)
    if error:
        return {"ok": False, "message": error, "batch": None, "rows": []}

    file_no = (schedule_no or "").strip() or next(
        (row.get("排班号", "").strip() for row in parsed if row.get("排班号", "").strip()), "")
    if not file_no:
        return {"ok": False, "message": "文件中没有可用的排班号", "batch": None, "rows": []}

    batch = find_batch(file_no)
    resumed = batch is not None and resume
    if batch is None:
        batch = {
            "id": _next_id(BATCH_TABLE),
            "排班号": file_no,
            "文件名": filename,
            "导入人": actor,
            "导入状态": "待审批",
            "创建时间": _now_text(),
            "更新时间": _now_text(),
            "上传次数": 1,
            "总行数": 0,
            "错误行数": 0,
            "已入队行数": 0,
            "冲突行数": 0,
        }
        store.rows(BATCH_TABLE).append(batch)
    else:
        batch["上传次数"] = int(batch.get("上传次数", 0)) + 1
        batch["文件名"] = filename
        batch["更新时间"] = _now_text()

    existing_rows = batch_rows(batch["id"])
    by_no = {str(row.get("来源行号")): row for row in existing_rows}
    by_key = {_row_key(row): row for row in existing_rows}
    source = f"文件 {filename}"

    touched: list[dict[str, Any]] = []
    for values in parsed:
        row_no = values["__row__"]
        normalized, errors, checks = _check_row(values)
        existing = by_no.get(row_no)
        if existing is None and normalized is not None:
            existing = by_key.get(_row_key(normalized))

        if existing is not None and existing.get("行状态") == "已改期":
            # 改期后的行以上次办理结果为准，重复上传不覆盖。
            touched.append(existing)
            continue

        row = existing or {
            "id": _next_id(ROW_TABLE),
            "batch_id": batch["id"],
            "排班号": batch["排班号"],
        }
        if existing is None:
            store.rows(ROW_TABLE).append(row)

        entered_before = existing is not None and existing.get("行状态") in {"已入队", "已改期"}
        row.update({
            "来源行号": row_no,
            # 已经入队的行保留首次入队时的来源，续传只记最近一次出现在哪个文件。
            "来源说明": (existing.get("来源说明") if entered_before else f"{source} 第 {row_no} 行"),
            "最近上传来源": f"{source} 第 {row_no} 行",
            "核查结果": checks,
            "更新时间": _now_text(),
        })

        if errors:
            row.update({
                "演练主题": values.get("演练主题", "").strip(),
                "演练日期": values.get("演练日期", "").strip(),
                "开始时间": values.get("开始时间", "").strip(),
                "结束时间": values.get("结束时间", "").strip(),
                "时段": "",
                "队伍名称": values.get("队伍名称", "").strip(),
                "科目": _normalize_subject(values.get("科目", "")),
                "场地": values.get("场地", "").strip(),
                "负责人": values.get("负责人", "").strip(),
                "通知人员": values.get("通知人员", "").strip(),
                "备注说明": values.get("备注说明", "").strip(),
                "行状态": "已驳回",
                "错误原因": errors,
                "错误类型": "字段核查",
                "冲突": False,
                "冲突说明": "",
                "占用状态": "未签发",
            })
            _invalidate_notice(row["id"], f"第 {row_no} 行核查不通过")
            touched.append(row)
            continue

        row.update(normalized)
        has_conflict, detail, deploy, conflicts = _conflict_detail(
            row, exclude_row_id=row["id"])
        row["冲突"] = has_conflict
        row["冲突说明"] = detail
        row["错误类型"] = "排班冲突" if has_conflict else ""

        booking = _issue_booking(row, actor=actor, deploy=deploy, conflicts=conflicts)
        if has_conflict:
            row["行状态"] = "已驳回"
            row["错误原因"] = [detail]
            row["占用状态"] = booking["占用状态"]
            _invalidate_notice(row["id"], detail)
        else:
            row["行状态"] = "已入队"
            row["错误原因"] = []
            row["占用状态"] = booking["占用状态"]
            _ensure_notice(row)
        touched.append(row)

    _refresh_batch(batch)
    return {
        "ok": True,
        "message": (
            f"排班 {batch['排班号']} 已续传（第 {batch['上传次数']} 次上传），沿用原排班号"
            if resumed else
            f"排班 {batch['排班号']} 已导入，共 {len(touched)} 行"
        ),
        "batch": batch,
        "rows": touched,
    }


def _issue_booking(
    row: dict[str, Any],
    *,
    actor: str,
    deploy: dict[str, Any] | None = None,
    conflicts: list[dict[str, Any]] | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """为一行的参演队签发（或更新）演练占用联。"""
    booking = booking_for_row(int(row["id"]))
    created = booking is None
    if booking is None:
        booking = {
            "id": _next_id(BOOKING_TABLE),
            "batch_id": row.get("batch_id"),
            "import_row_id": row.get("id"),
            "占用编号": f"YYZY-{row.get('排班号', '')}-{_next_id(BOOKING_TABLE):03d}",
            "签发给": "队伍调度",
            "签发人": actor,
            "签发时间": _now_text(),
            "被占用时段": [],
            "关联实战单": [],
            "变更说明": "",
        }
        store.rows(BOOKING_TABLE).append(booking)

    booking.update({
        "排班号": row.get("排班号"),
        "演练主题": row.get("演练主题"),
        "队伍名称": row.get("队伍名称"),
        "科目": row.get("科目"),
        "场地": row.get("场地"),
        "演练日期": row.get("演练日期"),
        "开始时间": row.get("开始时间"),
        "结束时间": row.get("结束时间"),
        "时段": row.get("时段"),
    })

    if status is not None:
        booking["占用状态"] = status
    elif deploy is not None:
        booking["占用状态"] = "已驳回"
        booking["优先级"] = "实战优先"
        booking["冲突实战单"] = deploy.get("id")
        booking["关联实战单"] = list({*(booking.get("关联实战单") or []), deploy.get("id")})
        if row.get("时段") not in booking["被占用时段"]:
            booking["被占用时段"] = [*booking.get("被占用时段", []), row.get("时段")]
        booking["变更说明"] = f"同队同时段实战出动（{_describe_deploy(deploy)}）优先，演练占用不生效"
    elif conflicts:
        owner = conflicts[0]
        booking["占用状态"] = "已驳回"
        booking["优先级"] = "占用冲突"
        booking["冲突占用"] = owner.get("占用编号")
        booking["变更说明"] = (
            f"同队同时段已持有演练占用联 {owner.get('占用编号')}（{owner.get('占用状态')}），不能重复占用")
    else:
        # 续传或重复上传时，已经生效的占用联保持生效，不回退到待审批。
        if created:
            booking["占用状态"] = "待审批"
            booking["变更说明"] = "已签发，待演练管理员审批"
        elif booking.get("占用状态") not in {"已生效", "待审批"}:
            booking["占用状态"] = "待审批"
        booking["优先级"] = "正常"
        booking["冲突实战单"] = None
        booking["冲突占用"] = None
    return booking


def _refresh_batch(batch: dict[str, Any]) -> None:
    rows = batch_rows(batch["id"])
    bookings = [booking for booking in store.rows(BOOKING_TABLE)
                if booking.get("batch_id") == batch["id"]]
    batch["总行数"] = len(rows)
    batch["错误行数"] = sum(1 for row in rows if row.get("行状态") == "已驳回")
    batch["已入队行数"] = sum(1 for row in rows if row.get("行状态") in {"已入队", "已改期"})
    batch["冲突行数"] = sum(1 for row in rows if row.get("冲突"))
    batch["待审批占用"] = sum(1 for booking in bookings if booking.get("占用状态") == "待审批")
    batch["已生效占用"] = sum(1 for booking in bookings if booking.get("占用状态") == "已生效")
    batch["更新时间"] = _now_text()

    if not rows:
        batch["导入状态"] = "待审批"
    elif batch["错误行数"] == len(rows):
        batch["导入状态"] = "全部驳回"
    elif batch["错误行数"]:
        batch["导入状态"] = "部分驳回"
    elif batch["待审批占用"]:
        batch["导入状态"] = "待审批"
    elif batch["已生效占用"]:
        batch["导入状态"] = "已审批"
    else:
        batch["导入状态"] = "待审批"


def batch_progress(batch_id: int) -> dict[str, Any] | None:
    batch = store.find(BATCH_TABLE, batch_id)
    if batch is None:
        return None
    rows = batch_rows(batch_id)
    bookings = [booking for booking in store.rows(BOOKING_TABLE)
                if booking.get("batch_id") == batch_id]
    entered = [row for row in rows if row.get("行状态") in {"已入队", "已改期"}]
    return {
        "batch": batch,
        "rows": rows,
        "bookings": bookings,
        "notices": notices_for_batch(batch_id),
        "changes": [change for change in store.rows(CHANGE_TABLE)
                    if change.get("batch_id") == batch_id],
        "counts": {
            "总行数": len(rows),
            "错误行": sum(1 for row in rows if row.get("行状态") == "已驳回"),
            "已入队行": len(entered),
            "冲突行": sum(1 for row in rows if row.get("冲突")),
            "占用联": len(bookings),
            "待审批占用": sum(1 for booking in bookings if booking.get("占用状态") == "待审批"),
            "已生效占用": sum(1 for booking in bookings if booking.get("占用状态") == "已生效"),
            "通知": len(notices_for_batch(batch_id)),
        },
        "已入队行号": sorted(int(row.get("来源行号", 0)) for row in entered),
    }


def list_batches() -> list[dict[str, Any]]:
    return sorted(store.rows(BATCH_TABLE), key=lambda item: int(item.get("id", 0)), reverse=True)


# ---------- 审批 ----------

def approve_booking(booking_id: int, actor: str = "演练管理员") -> tuple[dict[str, Any] | None, str]:
    """审批演练占用联：重新核对实战和其它占用，实战优先。"""
    booking = store.find(BOOKING_TABLE, booking_id)
    if booking is None:
        return None, f"演练占用联 {booking_id} 不存在"
    if booking.get("占用状态") == "已解除":
        return None, "占用联已解除，不能重新审批"
    if booking.get("占用状态") == "已驳回" and booking.get("优先级") == "占用冲突":
        return None, booking.get("变更说明") or "占用冲突未解决，不能审批"

    row = store.find(ROW_TABLE, int(booking.get("import_row_id", 0)))
    if row is not None and row.get("行状态") == "已驳回" and row.get("错误类型") == "字段核查":
        return None, f"第 {row.get('来源行号')} 行字段核查未通过，不能审批"

    deploy = deploy_conflict(
        booking.get("队伍名称", ""), booking.get("演练日期", ""),
        booking.get("开始时间", ""), booking.get("结束时间", ""))
    others = _slot_bookings_of_team(
        booking.get("队伍名称", ""), booking.get("演练日期", ""),
        booking.get("开始时间", ""), booking.get("结束时间", ""),
        exclude_row_id=booking.get("import_row_id"))

    if deploy is not None:
        booking["占用状态"] = "已驳回"
        booking["优先级"] = "实战优先"
        booking["冲突实战单"] = deploy.get("id")
        booking["关联实战单"] = list({*(booking.get("关联实战单") or []), deploy.get("id")})
        if booking.get("时段") not in booking.get("被占用时段", []):
            booking["被占用时段"] = [*booking.get("被占用时段", []), booking.get("时段")]
        booking["变更说明"] = (
            f"审批时发现同队同时段实战出动（{_describe_deploy(deploy)}）已生效，实战优先")
        _sync_row_after_decision(row, booking)
        _refresh_batch(batch_of(booking))
        return booking, booking["变更说明"]

    if others:
        owner = others[0]
        booking["占用状态"] = "已驳回"
        booking["优先级"] = "占用冲突"
        booking["冲突占用"] = owner.get("占用编号")
        booking["变更说明"] = (
            f"同队同时段已生效占用联 {owner.get('占用编号')}，不能重复占用")
        _sync_row_after_decision(row, booking)
        _refresh_batch(batch_of(booking))
        return booking, booking["变更说明"]

    booking["占用状态"] = "已生效"
    booking["优先级"] = "正常"
    booking["冲突实战单"] = None
    booking["冲突占用"] = None
    booking["变更说明"] = ""
    booking["审批人"] = actor
    booking["审批时间"] = _now_text()
    if row is not None:
        row["行状态"] = "已改期" if row.get("行状态") == "已改期" else "已入队"
        row["占用状态"] = "已生效"
        row["冲突"] = False
        row["冲突说明"] = ""
        row["错误原因"] = []
        row["错误类型"] = ""
        _ensure_notice(row)
    _refresh_batch(batch_of(booking))
    return booking, f"演练占用联 {booking['占用编号']} 已审批生效"


def _sync_row_after_decision(row: dict[str, Any] | None, booking: dict[str, Any]) -> None:
    if row is None:
        return
    row["占用状态"] = booking["占用状态"]
    row["冲突"] = True
    row["冲突说明"] = booking.get("变更说明", "")
    row["行状态"] = "已驳回"
    row["错误类型"] = "排班冲突"
    row["错误原因"] = [booking.get("变更说明", "")]
    _invalidate_notice(int(row.get("id", 0)), booking.get("变更说明", ""))


def submit_for_approval(batch_id: int, actor: str = "演练管理员") -> dict[str, Any]:
    """整批审批：逐张核对待审批占用联，冲突的让位给实战。"""
    batch = store.find(BATCH_TABLE, batch_id)
    if batch is None:
        return {"ok": False, "message": f"导入批次 {batch_id} 不存在", "bookings": []}
    pending = [
        booking for booking in store.rows(BOOKING_TABLE)
        if booking.get("batch_id") == batch_id and booking.get("占用状态") == "待审批"
    ]
    error_rows = [row for row in batch_rows(batch_id) if row.get("行状态") == "已驳回"]
    if not pending:
        return {
            "ok": False,
            "message": "没有待审批的演练占用联，请先导入或修正错误行后重新上传",
            "bookings": [],
            "error_rows": error_rows,
        }

    results = []
    for booking in pending:
        updated, message = approve_booking(int(booking["id"]), actor=actor)
        results.append({"booking": updated, "message": message})
    _refresh_batch(batch)
    effective = sum(1 for item in results if item["booking"] and item["booking"].get("占用状态") == "已生效")
    rejected = len(results) - effective
    return {
        "ok": True,
        "message": (
            f"排班 {batch['排班号']} 审批完成：{effective} 份占用联生效"
            + (f"，{rejected} 份让位给实战或重复占用" if rejected else "")
            + (f"；仍有 {len(error_rows)} 行错误待修正" if error_rows else "")
        ),
        "bookings": [item["booking"] for item in results],
        "error_rows": error_rows,
        "effective": effective,
        "rejected": rejected,
    }


# ---------- 改期与解除 ----------

def reschedule_booking(
    booking_id: int,
    *,
    new_date: str,
    new_start: str,
    new_end: str,
    reason: str,
    actor: str = "演练管理员",
) -> tuple[dict[str, Any] | None, str]:
    """办理改期：留下原被占用时刻和对应实战单，并重算通知能否执行。"""
    booking = store.find(BOOKING_TABLE, booking_id)
    if booking is None:
        return None, f"演练占用联 {booking_id} 不存在"
    date_text = _parse_date(new_date)
    start = _parse_time(new_start)
    end = _parse_time(new_end)
    if not date_text or not start or not end:
        return None, "改期后的日期或时段无法识别"
    if start >= end:
        return None, "改期后的开始时间必须早于结束时间"
    if not str(reason or "").strip():
        return None, "改期须说明原因"

    old = {
        "时段": booking.get("时段"),
        "演练日期": booking.get("演练日期"),
        "开始时间": booking.get("开始时间"),
        "结束时间": booking.get("结束时间"),
    }
    old_deploy = deploy_conflict(
        booking.get("队伍名称", ""), old["演练日期"], old["开始时间"], old["结束时间"])
    new_deploy = deploy_conflict(booking.get("队伍名称", ""), date_text, start, end)
    others = _slot_bookings_of_team(
        booking.get("队伍名称", ""), date_text, start, end,
        exclude_row_id=booking.get("import_row_id"))

    new_slot = _slot_key(date_text, start, end)
    related_deploys = list(dict.fromkeys([
        *(booking.get("关联实战单") or []),
        *([old_deploy["id"]] if old_deploy else []),
        *([new_deploy["id"]] if new_deploy else []),
    ]))
    occupied_slots = list(dict.fromkeys([*(booking.get("被占用时段") or []), old["时段"]]))
    occupied_slots = [slot for slot in occupied_slots if slot and slot != new_slot]

    record = {
        "id": _next_id(CHANGE_TABLE),
        "batch_id": booking.get("batch_id"),
        "booking_id": booking_id,
        "占用编号": booking.get("占用编号"),
        "队伍名称": booking.get("队伍名称"),
        "科目": booking.get("科目"),
        "变更类型": "改期",
        "原时段": old["时段"],
        "新时段": new_slot,
        "被占用时段": occupied_slots,
        "关联实战单": related_deploys,
        "关联实战说明": [
            _describe_deploy(deploy) for deploy in store.rows("team_deploy")
            if deploy.get("id") in related_deploys
        ],
        "变更原因": reason,
        "办理人": actor,
        "办理时间": _now_text(),
    }

    booking.update({
        "演练日期": date_text,
        "开始时间": start,
        "结束时间": end,
        "时段": new_slot,
        "被占用时段": occupied_slots,
        "关联实战单": related_deploys,
    })

    prior_status = booking.get("占用状态")
    if new_deploy is not None or others:
        booking["占用状态"] = "已驳回"
        booking["优先级"] = "实战优先" if new_deploy else "占用冲突"
        if new_deploy is not None:
            booking["冲突实战单"] = new_deploy.get("id")
            booking["变更说明"] = (
                f"改期至 {new_slot} 后与实战出动（{_describe_deploy(new_deploy)}）冲突，实战优先")
        else:
            booking["冲突占用"] = others[0].get("占用编号")
            booking["变更说明"] = (
                f"改期至 {new_slot} 后与占用联 {others[0].get('占用编号')} 冲突")
        record["结果"] = "改期后不可按新时段执行"
    else:
        # 审批过的占用联改到空闲时段后继续生效；从未审批过的仍需走审批。
        approved_before = bool(booking.get("审批时间"))
        booking["占用状态"] = "已生效" if (prior_status == "已生效" or approved_before) else "待审批"
        booking["优先级"] = "正常"
        booking["冲突实战单"] = None
        booking["冲突占用"] = None
        booking["变更说明"] = f"改期：{old['时段']} → {new_slot}；原因：{reason}"
        record["结果"] = "改期后可按新时段执行" if booking["占用状态"] == "已生效" else "改期后待审批"
    record["改期后占用状态"] = booking["占用状态"]
    store.rows(CHANGE_TABLE).append(record)

    row = store.find(ROW_TABLE, int(booking.get("import_row_id", 0)))
    if row is not None:
        row.update({
            "演练日期": date_text,
            "开始时间": start,
            "结束时间": end,
            "时段": new_slot,
            "行状态": "已改期" if booking["占用状态"] in {"已生效", "待审批"} else "已驳回",
            "占用状态": booking["占用状态"],
            "冲突": booking["占用状态"] == "已驳回",
            "冲突说明": booking["变更说明"] if booking["占用状态"] == "已驳回" else "",
            "错误原因": [booking["变更说明"]] if booking["占用状态"] == "已驳回" else [],
            "错误类型": "排班冲突" if booking["占用状态"] == "已驳回" else "",
            "更新时间": _now_text(),
        })
        if booking["占用状态"] == "已驳回":
            _invalidate_notice(row["id"], booking["变更说明"])
        else:
            _ensure_notice(row)
    _refresh_batch(batch_of(booking))

    return booking, (
        f"演练占用联 {booking['占用编号']} 已改期至 {new_slot}（原 {old['时段']}）；"
        f"改期后状态：{booking['占用状态']}"
    )


def release_booking(booking_id: int, reason: str = "") -> tuple[dict[str, Any] | None, str]:
    booking = store.find(BOOKING_TABLE, booking_id)
    if booking is None:
        return None, f"演练占用联 {booking_id} 不存在"
    booking["占用状态"] = "已解除"
    booking["变更说明"] = reason or "演练管理员解除占用"
    booking["解除时间"] = _now_text()
    row = store.find(ROW_TABLE, int(booking.get("import_row_id", 0)))
    if row is not None:
        row["占用状态"] = "已解除"
    _invalidate_notice(int(booking.get("import_row_id", 0)), booking["变更说明"])
    _refresh_batch(batch_of(booking))
    return booking, f"演练占用联 {booking['占用编号']} 已解除"


def change_booking_status(booking_id: int, action: str, remark: str = "",
                          actor: str = "演练管理员") -> tuple[dict[str, Any] | None, str]:
    if action == "审批生效":
        return approve_booking(booking_id, actor=actor)
    if action == "解除占用":
        return release_booking(booking_id, reason=remark)
    return None, f"动作「{action}」不属于演练占用联可执行范围"


def on_deploy_confirmed(deploy_id: int) -> list[dict[str, Any]]:
    """队伍调度确认实战出动后的联动入口，由队伍调度服务调用。"""
    deploy = store.find("team_deploy", deploy_id)
    if deploy is None:
        return []
    return invalidate_conflicting_bookings(deploy)


def invalidate_conflicting_bookings(deploy: dict[str, Any]) -> list[dict[str, Any]]:
    """实战出动确认后，让同队同时段的演练占用联自动让行。"""
    slot = parse_deploy_slot(deploy)
    if slot is None:
        return []
    affected = []
    for booking in list(live_bookings(deploy.get("队伍名称"))):
        if booking.get("演练日期") != slot["演练日期"]:
            continue
        if not _overlaps(booking.get("开始时间", ""), booking.get("结束时间", ""),
                         slot["开始时间"], slot["结束时间"]):
            continue
        booking["占用状态"] = "已驳回"
        booking["优先级"] = "实战优先"
        booking["冲突实战单"] = deploy.get("id")
        booking["关联实战单"] = list({*(booking.get("关联实战单") or []), deploy.get("id")})
        if booking.get("时段") not in booking.get("被占用时段", []):
            booking["被占用时段"] = [*booking.get("被占用时段", []), booking.get("时段")]
        booking["变更说明"] = (
            f"实战出动（{_describe_deploy(deploy)}）已确认，演练占用自动让行")
        row = store.find(ROW_TABLE, int(booking.get("import_row_id", 0)))
        _sync_row_after_decision(row, booking)
        _refresh_batch(batch_of(booking))
        affected.append(booking)
    return affected


def booking_execution_view(booking_id: int) -> dict[str, Any] | None:
    """办理变更时用：整场、以及已经通知的科目还能不能按原时段执行。"""
    booking = store.find(BOOKING_TABLE, booking_id)
    if booking is None:
        return None
    row = store.find(ROW_TABLE, int(booking.get("import_row_id", 0)))
    notice = notice_for_row(int(booking.get("import_row_id", 0)))
    deploy = deploy_conflict(
        booking.get("队伍名称", ""), booking.get("演练日期", ""),
        booking.get("开始时间", ""), booking.get("结束时间", ""))
    effective = booking.get("占用状态") == "已生效"
    executable = effective and deploy is None
    notice_live = notice is not None and notice.get("通知状态") in {"已发出", "待重发"}
    notice_executable = executable and notice_live

    if executable:
        whole = "整场可按原时段执行"
    elif deploy is not None:
        whole = f"整场不能按原时段执行：同队同时段实战出动（{_describe_deploy(deploy)}）优先"
    else:
        whole = f"整场不能按原时段执行：演练占用联状态为{booking.get('占用状态')}"

    if notice is None:
        notice_note = "该科目没有发出到场通知"
    elif notice_executable:
        notice_note = (
            f"已通知科目（{booking.get('科目')}）可按原时段执行，通知人员：{notice.get('通知人员')}")
    elif not notice_live:
        notice_note = f"已通知科目不能执行：通知状态为{notice.get('通知状态')}"
    else:
        notice_note = f"已通知科目不能按原时段执行：{whole}"

    return {
        "占用联": booking,
        "整场可执行": executable,
        "整场说明": whole,
        "已通知科目可执行": notice_executable,
        "通知说明": notice_note,
        "通知": notice,
        "行": row,
    }


# ---------- 队伍调度读取占用联 ----------

def dispatch_options(team: str | None = None, deploy_id: int | None = None) -> dict[str, Any]:
    """队伍调度读演练占用联，判断该确认哪项出动；实战始终优先。"""
    target = store.find("team_deploy", deploy_id) if deploy_id else None
    if deploy_id and target is None:
        return {"error": f"调度单 {deploy_id} 不存在"}

    options: list[dict[str, Any]] = []
    for deploy in ([target] if target is not None else store.rows("team_deploy")):
        if team is not None and deploy.get("队伍名称") != team:
            continue
        slot = parse_deploy_slot(deploy)
        held = []
        if slot is not None:
            for booking in store.rows(BOOKING_TABLE):
                if booking.get("队伍名称") != deploy.get("队伍名称"):
                    continue
                if booking.get("占用状态") not in {"待审批", "已生效", "已驳回"}:
                    continue
                if booking.get("演练日期") != slot["演练日期"]:
                    continue
                if not _overlaps(slot["开始时间"], slot["结束时间"],
                                 booking.get("开始时间", ""), booking.get("结束时间", "")):
                    continue
                held.append({
                    "占用编号": booking.get("占用编号"),
                    "科目": booking.get("科目"),
                    "场地": booking.get("场地"),
                    "时段": booking.get("时段"),
                    "占用状态": booking.get("占用状态"),
                    "建议": (
                        "演练让行，实战优先" if booking.get("占用状态") in {"待审批", "已驳回"}
                        else "占用联已生效，需先解除或改期"
                    ),
                })
        live = deploy_status(deploy) in LIVE_DEPLOY_STATUSES
        options.append({
            "调度单": deploy.get("id"),
            "队伍名称": deploy.get("队伍名称"),
            "目标区域": deploy.get("目标区域"),
            "出动时间": deploy.get("出动时间"),
            "调度状态": deploy_status(deploy),
            "可执行": live,
            "演练占用": held,
            "决策": "确认实战出动" if live else "不需要确认",
            "说明": (
                "同队同时段有演练占用，实战优先，确认实战后演练占用联让行"
                if live and held else ""
            ),
        })
    return {"team": team, "deploy_id": deploy_id, "options": options}


# ---------- 通知执行与车辆 ----------

def notice_sendability(notice_id: int) -> dict[str, Any] | None:
    """检查通信搭建的场地和到场通知现在还能不能执行。"""
    notice = store.find(NOTICE_TABLE, notice_id)
    if notice is None:
        return None
    booking = booking_for_row(int(notice.get("import_row_id", 0)))
    deploy = deploy_conflict(
        notice.get("队伍名称", ""), notice.get("演练日期", ""),
        notice.get("开始时间", ""), notice.get("结束时间", ""))
    if notice.get("通知状态") not in {"已发出", "待重发"}:
        executable, note = False, f"通知状态为{notice.get('通知状态')}，不能执行"
    elif booking is None:
        executable, note = False, "没有对应的演练占用联，不能执行"
    elif deploy is not None:
        executable, note = False, (
            f"同队同时段实战出动（{_describe_deploy(deploy)}）已确认，实战优先，不能执行")
    elif booking.get("占用状态") != "已生效":
        executable, note = False, f"演练占用联状态为{booking.get('占用状态')}，尚未生效，不能执行"
    else:
        executable, note = True, "通信搭建已安排，通知可按原时段执行"
    return {
        "通知": notice,
        "占用联": booking,
        "可执行": executable,
        "说明": note,
        "场地": notice.get("场地"),
        "通知人员": notice.get("通知人员"),
        "时段": notice.get("时段"),
        "发出方": notice.get("发出方"),
    }


def send_notice(notice_id: int, base: str = "演练场地") -> dict[str, Any] | None:
    view = notice_sendability(notice_id)
    if view is None:
        return None
    notice = view["通知"]
    if not view["可执行"]:
        return {"ok": False, "message": view["说明"], "notice": notice, "executable": False}
    notice["通知状态"] = "已发出"
    notice["发出时间"] = _now_text()
    notice["通知内容"] = (
        f"请于{notice.get('演练日期')} {notice.get('开始时间')}前到达"
        f"{notice.get('场地') or base}参加通信搭建")
    return {"ok": True, "message": "通信搭建通知已发出", "notice": notice, "executable": True}


def dispatch_vehicle(row_id: int, vehicle_no: str = "") -> dict[str, Any] | None:
    """按科目试派车辆：非冲突科目可派，冲突科目拒绝并说明原因。"""
    row = store.find(ROW_TABLE, row_id)
    if row is None:
        return None
    booking = booking_for_row(row_id)
    if row.get("行状态") == "已驳回":
        reason = "；".join(row.get("错误原因") or []) or "该行未入队"
        return {
            "ok": False, "可派车": False, "row": row, "booking": booking,
            "message": f"第 {row.get('来源行号')} 行（{row.get('科目')}）不能派车：{reason}",
        }
    if booking is None or booking.get("占用状态") != "已生效":
        status = booking.get("占用状态") if booking else "未签发"
        deploy = deploy_conflict(
            row.get("队伍名称", ""), row.get("演练日期", ""),
            row.get("开始时间", ""), row.get("结束时间", ""))
        reason = (
            f"同队同时段已有实战出动（{_describe_deploy(deploy)}），实战优先"
            if deploy is not None else f"演练占用联状态为{status}")
        return {
            "ok": False, "可派车": False, "row": row, "booking": booking,
            "message": f"第 {row.get('来源行号')} 行（{row.get('科目')}）不能派车：{reason}",
        }
    deploy = deploy_conflict(
        booking.get("队伍名称", ""), booking.get("演练日期", ""),
        booking.get("开始时间", ""), booking.get("结束时间", ""))
    if deploy is not None:
        return {
            "ok": False, "可派车": False, "row": row, "booking": booking,
            "message": f"第 {row.get('来源行号')} 行（{row.get('科目')}）不能派车："
                       f"同队同时段实战出动（{_describe_deploy(deploy)}）优先",
        }
    return {
        "ok": True, "可派车": True, "row": row, "booking": booking,
        "message": (
            f"第 {row.get('来源行号')} 行（{row.get('科目')}）已派车"
            + (f"（{vehicle_no}）" if vehicle_no else "")
            + f"，可按 {booking.get('时段')} 执行"
        ),
    }


def continue_schedule(batch_id: int) -> dict[str, Any] | None:
    """继续处理未开始的安排：按时间顺序列出还没执行的占用联。"""
    batch = store.find(BATCH_TABLE, batch_id)
    if batch is None:
        return None
    slots: list[dict[str, Any]] = []
    for row in batch_rows(batch_id):
        booking = booking_for_row(int(row.get("id", 0)))
        if booking is None or booking.get("占用状态") not in {"待审批", "已生效"}:
            continue
        deploy = deploy_conflict(
            booking.get("队伍名称", ""), booking.get("演练日期", ""),
            booking.get("开始时间", ""), booking.get("结束时间", ""))
        slots.append({
            "row_id": row.get("id"),
            "来源行号": row.get("来源行号"),
            "排班号": row.get("排班号"),
            "科目": row.get("科目"),
            "队伍名称": row.get("队伍名称"),
            "场地": row.get("场地"),
            "时段": booking.get("时段"),
            "占用编号": booking.get("占用编号"),
            "占用状态": booking.get("占用状态"),
            "可执行": booking.get("占用状态") == "已生效" and deploy is None,
            "说明": (
                "待审批，审批后才能执行" if booking.get("占用状态") == "待审批"
                else ("可继续处理" if deploy is None else "实战优先，不能执行")
            ),
        })
    slots.sort(key=lambda item: (item["时段"] or "", item["科目"] or "", item["队伍名称"] or ""))
    return {"batch": batch, "未开始安排": slots, "数量": len(slots)}


# ---------- 快照 ----------

def snapshot() -> dict[str, Any]:
    bookings = store.rows(BOOKING_TABLE)
    return {
        "排班批次": len(store.rows(BATCH_TABLE)),
        "导入行": len(store.rows(ROW_TABLE)),
        "演练占用联": len(bookings),
        "待审批占用": sum(1 for item in bookings if item.get("占用状态") == "待审批"),
        "已生效占用": sum(1 for item in bookings if item.get("占用状态") == "已生效"),
        "通知": len(store.rows(NOTICE_TABLE)),
        "变更": len(store.rows(CHANGE_TABLE)),
    }
