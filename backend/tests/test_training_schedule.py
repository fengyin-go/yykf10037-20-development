"""测试演练排班导入、占用联、通知和改期。

覆盖题目里的关键场景：
- 一个下载的计划含通信搭建和搜救两项科目，导入后未审批；
- 搜救队接到当天同一时段的实战任务，两个排班冲突，实战优先；
- 不依赖这支搜救队的通信科目已通知人员到场，能否继续组织取决于实际生效安排；
- 人工登记的演练照常可查，新文件逐队/逐时段/逐科目核查，错误行标明来源；
- 上传中断后按原排班号续做，能查到哪几行已经入队；
- 改期留下原被占用时刻和对应实战单；
- 重复上传同一文件不会重复入队、也不会把已生效占用回退。
"""
from __future__ import annotations

import io
import unittest

from app.services import training_schedule as schedule
from app.store import Store, store


def csv_bytes(rows: list[list[str]], header: list[str] | None = None) -> bytes:
    header = header or schedule.TEMPLATE_COLUMNS
    output = io.StringIO()
    writer = __import__("csv").writer(output, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def reset_store() -> None:
    fresh = Store()
    store._tables = fresh._tables


BASE_ROWS = [
    ["PA-T1", "冬季综合应急演练", "2026-12-08", "09:00", "12:00",
     "通信保障组", "通信搭建", "晋安区演练场", "周文", "通信值班员", ""],
    ["PA-T1", "冬季综合应急演练", "2026-12-08", "09:00", "12:00",
     "福州市消防救援支队一队", "搜救", "晋安区演练场", "陈志强", "一队值班员", ""],
]


def add_deploy(team: str, when: str, status: str = "草稿") -> dict:
    deploy = {
        "id": max((int(r["id"]) for r in store.rows("team_deploy")), default=0) + 1,
        "队伍名称": team, "出动人数": 30, "装备清单": "标准装备",
        "出动时间": when, "目标区域": "实战区域", "负责人": "值班队长",
        "调度状态": status, "status": status, "pending": True, "abnormal": False,
    }
    store.rows("team_deploy").append(deploy)
    return deploy


class ScheduleTestCase(unittest.TestCase):
    def setUp(self) -> None:
        reset_store()

    def import_rows(self, rows, filename="plan.csv", **kwargs):
        return schedule.import_schedule(filename, csv_bytes(rows), **kwargs)


class TestImportChecks(ScheduleTestCase):
    def test_error_row_keeps_source_line(self):
        rows = [*BASE_ROWS, ["PA-T1", "冬季综合应急演练", "2026-12-08", "09:00", "12:00",
                            "不存在的队伍", "搜救", "", "", "", ""]]
        result = self.import_rows(rows)
        self.assertTrue(result["ok"])
        batch = result["batch"]
        self.assertEqual(batch["总行数"], 3)
        self.assertEqual(batch["错误行数"], 1)

        bad = schedule.batch_rows(batch["id"])[-1]
        self.assertEqual(bad["行状态"], "已驳回")
        self.assertEqual(bad["来源说明"], "文件 plan.csv 第 4 行")
        self.assertIn("不在名册", "；".join(bad["错误原因"]))
        self.assertTrue(bad["核查结果"]["参演队"].startswith("不通过"))
        self.assertTrue(bad["核查结果"]["时段"].startswith("通过"))

    def test_checks_team_slot_and_subject_separately(self):
        rows = [["PA-T1", "冬季综合应急演练", "2026/12/08", "9:00", "8:00",
                 "演练预备队", "", "", "", "", ""]]
        result = self.import_rows(rows)
        row = schedule.batch_rows(result["batch"]["id"])[0]
        reasons = "；".join(row["错误原因"])
        self.assertIn("参演队当前不可执行", reasons)
        self.assertIn("开始时间必须早于结束时间", reasons)
        self.assertIn("科目为空", reasons)
        self.assertEqual(row["行状态"], "已驳回")
        self.assertEqual(row["来源行号"], "2")

    def test_missing_columns_rejected(self):
        result = schedule.import_schedule("plan.csv", csv_bytes([], header=["排班号", "队伍名称"]))
        self.assertFalse(result["ok"])
        self.assertIn("表头缺少列", result["message"])

    def test_manual_training_records_still_listed(self):
        items, total = __import__("app.services", fromlist=["service_for"]).service_for(
            "training").list_entries()
        self.assertEqual(total, 4)
        self.assertEqual(items[0]["演练主题"], "城市洪涝应急救援演练")


class TestResumeImport(ScheduleTestCase):
    def test_resume_keeps_entered_rows_and_row_numbers(self):
        first = self.import_rows(BASE_ROWS)
        batch_id = first["batch"]["id"]

        # 上传中断后，同一个排班号再传一次更完整的文件
        second = self.import_rows(
            [*BASE_ROWS,
             ["PA-T1", "冬季综合应急演练", "2026-12-08", "13:00", "16:00",
              "市医疗急救中心", "医疗救护", "晋安区演练场", "周敏", "急救值班员", ""]],
            filename="plan-full.csv", resume=True)

        self.assertIn("沿用原排班号", second["message"])
        self.assertEqual(second["batch"]["id"], batch_id)
        self.assertEqual(second["batch"]["上传次数"], 2)
        progress = schedule.batch_progress(batch_id)
        self.assertEqual(progress["已入队行号"], [2, 3, 4])

        rows = schedule.batch_rows(batch_id)
        self.assertEqual(len(rows), 3)  # 没有重复入队
        # 第2行沿用首次上传的来源说明，可以查到“哪几行已经入队”
        self.assertEqual(rows[0]["来源说明"], "文件 plan.csv 第 2 行")
        self.assertEqual(rows[0]["最近上传来源"], "文件 plan-full.csv 第 2 行")
        self.assertEqual(rows[2]["来源说明"], "文件 plan-full.csv 第 4 行")

    def test_reupload_does_not_duplicate_or_downgrade(self):
        first = self.import_rows(BASE_ROWS)
        batch_id = first["batch"]["id"]
        schedule.submit_for_approval(batch_id)
        booking = schedule.booking_for_row(schedule.batch_rows(batch_id)[0]["id"])
        self.assertEqual(booking["占用状态"], "已生效")

        self.import_rows(BASE_ROWS)
        self.assertEqual(len(schedule.batch_rows(batch_id)), 2)
        self.assertEqual(len(store.rows(schedule.BOOKING_TABLE)), 2)
        self.assertEqual(booking["占用状态"], "已生效")


class TestConflictWithLiveDeploy(ScheduleTestCase):
    def test_same_slot_deploy_wins_at_import(self):
        add_deploy("福州市消防救援支队一队", "2026-12-08 09:00", status="已出动")
        self.import_rows(BASE_ROWS)
        rows = schedule.batch_rows(1)
        rescue = next(r for r in rows if r["科目"] == "搜救")
        comm = next(r for r in rows if r["科目"] == "通信搭建")

        self.assertEqual(rescue["行状态"], "已驳回")
        self.assertIn("实战优先", rescue["冲突说明"])
        self.assertEqual(comm["行状态"], "已入队")
        bookings = {b["科目"]: b for b in store.rows(schedule.BOOKING_TABLE)}
        self.assertEqual(bookings["搜救"]["占用状态"], "已驳回")
        self.assertEqual(bookings["通信搭建"]["占用状态"], "待审批")
        self.assertEqual(rescue["来源说明"], "文件 plan.csv 第 3 行")

    def test_deploy_confirmed_between_import_and_approval(self):
        self.import_rows(BASE_ROWS)
        # 导入后、审批前，搜救队接到当天同一时段的实战任务
        deploy = add_deploy("福州市消防救援支队一队", "2026-12-08 10:00")
        result = schedule.submit_for_approval(1)

        bookings = {b["科目"]: b for b in store.rows(schedule.BOOKING_TABLE)}
        self.assertEqual(bookings["搜救"]["占用状态"], "已驳回")
        self.assertEqual(bookings["搜救"]["冲突实战单"], deploy["id"])
        self.assertEqual(bookings["通信搭建"]["占用状态"], "已生效")
        self.assertEqual(result["effective"], 1)
        self.assertEqual(result["rejected"], 1)

        row = next(r for r in schedule.batch_rows(1) if r["科目"] == "搜救")
        self.assertEqual(row["行状态"], "已驳回")
        self.assertTrue(row["冲突"])

    def test_communication_notice_executability_follows_booking(self):
        add_deploy("福州市消防救援支队一队", "2026-12-08 09:00", status="已出动")
        self.import_rows(BASE_ROWS)
        schedule.submit_for_approval(1)
        notice = next(iter(store.rows(schedule.NOTICE_TABLE)))
        view = schedule.notice_sendability(notice["id"])
        self.assertTrue(view["可执行"])
        self.assertIn("可按原时段执行", view["说明"])
        self.assertEqual(view["场地"], "晋安区演练场")
        self.assertEqual(view["通知人员"], "通信值班员")

    def test_notice_blocked_when_whole_plan_not_effective(self):
        self.import_rows([BASE_ROWS[0]])  # 只有通信科目
        add_deploy("通信保障组", "2026-12-08 09:30", status="已出动")
        # 审批时会发现通信组也有实战任务
        schedule.submit_for_approval(1)
        notice = next(iter(store.rows(schedule.NOTICE_TABLE)))
        notice["通知状态"] = "已发出"  # 通知已经发出
        view = schedule.notice_sendability(notice["id"])
        self.assertFalse(view["可执行"])
        self.assertIn("实战优先", view["说明"])

    def test_confirm_deploy_releases_booking(self):
        self.import_rows(BASE_ROWS)
        schedule.submit_for_approval(1)
        deploy = add_deploy("福州市消防救援支队一队", "2026-12-08 11:00")
        release = schedule.on_deploy_confirmed(deploy["id"])
        self.assertEqual(len(release), 1)
        self.assertEqual(release[0]["占用状态"], "已驳回")
        comm = schedule.booking_for_row(schedule.batch_rows(1)[0]["id"])
        self.assertEqual(comm["占用状态"], "已生效")


class TestReschedule(ScheduleTestCase):
    def test_reschedule_keeps_occupied_slot_and_deploy(self):
        self.import_rows(BASE_ROWS)
        schedule.submit_for_approval(1)
        rescue_row = next(r for r in schedule.batch_rows(1) if r["科目"] == "搜救")
        booking = schedule.booking_for_row(rescue_row["id"])
        deploy = add_deploy("福州市消防救援支队一队", "2026-12-08 09:00")
        schedule.on_deploy_confirmed(deploy["id"])

        updated, message = schedule.reschedule_booking(
            booking["id"], new_date="2026-12-09", new_start="09:00", new_end="12:00",
            reason="避让实战任务")
        self.assertIn("已改期", message)
        self.assertEqual(updated["时段"], "2026-12-09 09:00-12:00")
        self.assertIn("2026-12-08 09:00-12:00", updated["被占用时段"])
        self.assertIn(deploy["id"], updated["关联实战单"])
        self.assertEqual(updated["占用状态"], "已生效")

        change = store.rows(schedule.CHANGE_TABLE)[-1]
        self.assertEqual(change["原时段"], "2026-12-08 09:00-12:00")
        self.assertIn(deploy["id"], change["关联实战单"])

    def test_reschedule_requires_reason(self):
        self.import_rows(BASE_ROWS)
        schedule.submit_for_approval(1)
        booking = store.rows(schedule.BOOKING_TABLE)[0]
        updated, message = schedule.reschedule_booking(
            booking["id"], new_date="2026-12-09", new_start="09:00", new_end="12:00",
            reason="")
        self.assertIsNone(updated)
        self.assertIn("须说明原因", message)

    def test_change_view_reports_whole_and_notified_subject(self):
        self.import_rows(BASE_ROWS)
        schedule.submit_for_approval(1)
        booking = next(b for b in store.rows(schedule.BOOKING_TABLE) if b["科目"] == "通信搭建")
        view = schedule.booking_execution_view(booking["id"])
        self.assertTrue(view["整场可执行"])
        self.assertTrue(view["已通知科目可执行"])
        self.assertIn("可按原时段执行", view["通知说明"])

        add_deploy("通信保障组", "2026-12-08 09:00", status="已出动")
        view = schedule.booking_execution_view(booking["id"])
        self.assertFalse(view["整场可执行"])
        self.assertFalse(view["已通知科目可执行"])


class TestVehiclesAndContinue(ScheduleTestCase):
    def test_dispatch_vehicle_for_non_conflicting_and_conflicting_subject(self):
        add_deploy("福州市消防救援支队一队", "2026-12-08 09:00", status="已出动")
        self.import_rows(BASE_ROWS)
        schedule.submit_for_approval(1)
        rows = schedule.batch_rows(1)
        comm = next(r for r in rows if r["科目"] == "通信搭建")
        rescue = next(r for r in rows if r["科目"] == "搜救")

        ok = schedule.dispatch_vehicle(comm["id"], vehicle_no="闽A-12345")
        self.assertTrue(ok["可派车"])
        blocked = schedule.dispatch_vehicle(rescue["id"], vehicle_no="闽A-99999")
        self.assertFalse(blocked["可派车"])
        self.assertIn("实战优先", blocked["message"])

    def test_continue_schedule_lists_unfinished(self):
        self.import_rows(BASE_ROWS)
        schedule.submit_for_approval(1)
        result = schedule.continue_schedule(1)
        self.assertEqual(result["数量"], 2)
        self.assertTrue(all(item["可执行"] for item in result["未开始安排"]))


class TestDispatchOptions(ScheduleTestCase):
    def test_team_deploy_reads_bookings_and_prefers_live(self):
        self.import_rows(BASE_ROWS)
        schedule.submit_for_approval(1)
        deploy = add_deploy("福州市消防救援支队一队", "2026-12-08 09:00", status="待确认")
        options = schedule.dispatch_options(team="福州市消防救援支队一队", deploy_id=deploy["id"])
        entry = options["options"][0]
        self.assertEqual(entry["决策"], "确认实战出动")
        self.assertEqual(entry["演练占用"][0]["建议"], "占用联已生效，需先解除或改期")


if __name__ == "__main__":
    unittest.main()
