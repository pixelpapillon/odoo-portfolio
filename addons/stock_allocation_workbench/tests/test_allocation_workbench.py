from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestAllocationWorkbench(TransactionCase):
    """用真实岗位和订单快照验证缺货工作台的关键结果。"""

    @classmethod
    def setUpClass(cls):
        # 测试创建独立用户与客户。模型权限和记录规则与真实页面一致。
        super().setUpClass()
        internal_group = cls.env.ref("base.group_user")
        planner_group = cls.env.ref("stock_allocation_workbench.group_allocation_planner")
        manager_group = cls.env.ref("stock_allocation_workbench.group_allocation_manager")
        cls.planner, cls.peer, cls.manager, cls.visitor = cls.env["res.users"].create([
            {
                "name": name,
                "login": login,
                "groups_id": [Command.set([internal_group.id, *group.ids])],
            }
            for name, login, group in (
                ("华东计划员", "test_allocation_planner", planner_group),
                ("华南计划员", "test_allocation_peer", planner_group),
                ("供应链主管", "test_allocation_manager", manager_group),
                ("普通内部用户", "test_allocation_visitor", cls.env["res.groups"]),
            )
        ])
        cls.customer = cls.env["res.partner"].create({"name": "模拟批发客户"})
        cls.now = fields.Datetime.now()
        cls.today = fields.Date.today()
        cls.batches = cls.env["allocation.batch"].with_user(cls.planner)

    def _create_batch(self, available_qty=100, owner=None):
        # owner 是快照负责人，切换到该用户走业务入口创建记录。
        owner = owner or self.planner
        return self.batches.with_user(owner).create({
            "name": "模拟仓滤芯缺货", "sku": "FILTER-X1", "warehouse": "模拟仓",
            "available_qty": available_qty, "owner_id": owner.id,
        })

    def _create_demand(self, batch, reference, quantity, ordered_days_ago, due_in_days, priority=0):
        # 自然日期控制交期，带时间的字段独立决定 FIFO 的顺序。
        return batch.env["allocation.demand"].create({
            "batch_id": batch.id,
            "reference": reference,
            "partner_id": self.customer.id,
            "quantity": quantity,
            "ordered_at": self.now - timedelta(days=ordered_days_ago),
            "promised_date": self.today + timedelta(days=due_in_days),
            "priority": priority,
        })

    def _standard_batch(self, available_qty=100):
        # 同一输入给出两个不同策略，便于逐行核对 Odoo 页面上的数字。
        batch = self._create_batch(available_qty)
        self._create_demand(batch, "SO-A", 60, 7, 3)
        self._create_demand(batch, "SO-B", 60, 5, 1)
        self._create_demand(batch, "SO-C", 40, 3, 0)
        return batch

    def _submit(self, batch, strategy="fifo"):
        # 模拟前端持有当前修订号，并带上独立的经营理由供主管审核。
        revision = batch.get_workbench()["batch"]["revision"]
        return batch.action_submit_plan(strategy, revision, "基于当前库存支持主管审批。")

    def test_fifo_and_due_have_the_expected_conservation_and_tradeoff(self):
        batch = self._standard_batch()
        payload = batch.get_workbench()
        rows = {row["reference"]: row for row in payload["rows"]}

        # 库存相同，总分配和总缺口相同。订单级受益者与齐套数量不同。
        totals = payload["totals"]
        self.assertEqual((totals["demand"], totals["allocated"], totals["shortage"]), (160, 100, 60))
        self.assertEqual((totals["fifo_complete"], totals["due_complete"]), (1, 2))
        self.assertEqual({key: (row["fifo"], row["due"], row["delta"]) for key, row in rows.items()}, {
            "SO-A": (60, 0, -60), "SO-B": (40, 60, 20), "SO-C": (0, 40, 40),
        })
        self.assertEqual(
            ([rows[key]["fifo_rank"] for key in ("SO-A", "SO-B", "SO-C")],
             [rows[key]["due_rank"] for key in ("SO-A", "SO-B", "SO-C")]),
            ([1, 2, 3], [3, 2, 1]),
        )
        self.assertEqual(rows["SO-A"]["fifo_remaining"], 40)
        self.assertEqual(rows["SO-C"]["due_remaining"], 60)

        # 两套策略各自总量不超过 100，任何订单也拿不到负数或超出自己需求的件数。
        for strategy in ("fifo", "due"):
            self.assertLessEqual(sum(row[strategy] for row in rows.values()), batch.available_qty)
            self.assertTrue(all(0 <= row[strategy] <= row["quantity"] for row in rows.values()))

    def test_priority_dates_times_and_ids_set_a_stable_order(self):
        batch = self._create_batch(10)
        first = self._create_demand(batch, "SO-TIE-1", 5, 3, 3)
        self._create_demand(batch, "SO-TIE-2", 5, 3, 3)
        self._create_demand(batch, "SO-EARLY", 5, 3, 1)
        self._create_demand(batch, "SO-SAME-DAY-PRIORITY", 5, 2, 3, priority=1)
        self._create_demand(batch, "SO-SAME-DAY-LATER", 5, 2, 3)
        self._create_demand(batch, "SO-LATE-PRIORITY", 5, 2, 6, priority=2)
        rows = {row["reference"]: row for row in batch.get_workbench()["rows"]}

        # FIFO 同时刻以行 ID 定序。交期优先先看承诺日，同日再看优先级。
        self.assertEqual(rows["SO-TIE-1"]["id"], first.id)
        self.assertEqual(rows["SO-TIE-1"]["fifo_rank"], 1)
        self.assertEqual(rows["SO-TIE-2"]["fifo_rank"], 2)
        self.assertEqual(rows["SO-EARLY"]["due_rank"], 1)
        self.assertEqual(rows["SO-SAME-DAY-PRIORITY"]["due_rank"], 2)
        self.assertEqual(rows["SO-TIE-1"]["due_rank"], 3)
        self.assertEqual(rows["SO-TIE-2"]["due_rank"], 4)
        self.assertEqual(rows["SO-SAME-DAY-LATER"]["due_rank"], 5)
        self.assertEqual(rows["SO-LATE-PRIORITY"]["due_rank"], 6)
        self.assertEqual(rows["SO-TIE-1"]["fifo"], 5)
        self.assertEqual(rows["SO-TIE-1"]["due"], 0)

    def test_zero_stock_and_empty_batch(self):
        # 允许零库存，以便明确区分「尚无需求」和「有需求但一件也没有」。
        empty = self._create_batch(0).get_workbench()
        self.assertEqual(empty["rows"], [])
        self.assertEqual(empty["totals"]["demand"], 0)

        payload = self._standard_batch(0).get_workbench()
        self.assertEqual(payload["totals"]["allocated"], 0)
        self.assertEqual(payload["totals"]["shortage"], 160)
        self.assertEqual((payload["totals"]["fifo_complete"], payload["totals"]["due_complete"]), (0, 0))
        self.assertTrue(all(row["fifo"] == row["due"] == 0 for row in payload["rows"]))

    def test_record_rules_and_approval_are_enforced_in_python(self):
        batch = self._standard_batch()
        peer_batch = self._create_batch(owner=self.peer)
        plan_id = self._submit(batch, "due")
        self.assertFalse(batch.get_workbench()["batch"]["can_approve"])
        self.assertTrue(batch.with_user(self.manager).get_workbench()["batch"]["can_approve"])

        # 相同 URL 背后的模型也执行记录规则，知道记录 ID 不等于拥有访问权。
        self.assertEqual(self.batches.search([("id", "in", [batch.id, peer_batch.id])]), batch)
        with self.assertRaises(AccessError):
            batch.with_user(self.peer).get_workbench()
        with self.assertRaises(AccessError):
            batch.with_user(self.visitor).get_workbench()
        with self.assertRaises(AccessError):
            batch.action_approve_plan(plan_id)

        # 沿需求、方案和快照三条入口分别验证，避免只通过工作台入口隔离。
        plan = batch.env["allocation.plan"].browse(plan_id)
        for record, key in (
            (batch.demand_ids[0], "reference"),
            (plan, "reason"),
            (plan.line_ids[0], "allocated_qty"),
        ):
            with self.assertRaises(AccessError):
                record.with_user(self.peer).read([key])

        # 尝试从另一个批次审批同一方案，主管也会得到一致性错误。
        with self.assertRaises(UserError):
            peer_batch.with_user(self.manager).action_approve_plan(plan_id)

    def test_stale_preview_and_stale_submission_after_source_changes(self):
        batch = self._standard_batch()
        revision = batch.get_workbench()["batch"]["revision"]
        old_plan_id = self._submit(batch, "due")

        # 改需求行是新输入，已经在另一个页面打开的旧预览随即失效。
        batch.demand_ids.filtered(lambda row: row.reference == "SO-A").write({"quantity": 65})
        child_revision = batch.get_workbench()["batch"]["revision"]
        self.assertGreater(child_revision, revision)
        with self.assertRaises(UserError):
            batch.action_submit_plan("fifo", revision, "使用已经过期的需求预览")
        with self.assertRaises(UserError):
            batch.with_user(self.manager).action_approve_plan(old_plan_id)

        # 修改批次可分配数量同样是新输入，审批端还会重新核对修订号。
        new_plan_id = self._submit(batch)
        batch.write({"available_qty": 90})
        new_payload = batch.get_workbench()
        self.assertGreater(new_payload["batch"]["revision"], child_revision)
        self.assertEqual(new_payload["totals"]["allocated"], 90)
        with self.assertRaises(UserError):
            batch.action_submit_plan("fifo", child_revision, "使用已经过期的库存预览")
        with self.assertRaises(UserError):
            batch.with_user(self.manager).action_approve_plan(new_plan_id)

    def test_approval_is_idempotent_freezes_the_snapshot_and_blocks_input_edits(self):
        batch = self._standard_batch()
        fifo_id = self._submit(batch)
        due_id = self._submit(batch, "due")
        manager_batch = batch.with_user(self.manager)
        manager_plan = manager_batch.env["allocation.plan"].browse(due_id)

        # 第一次审批固定获胜方案；重复相同按钮只返回同一个已审批方案。
        self.assertEqual(manager_batch.action_approve_plan(due_id), due_id)
        self.assertEqual(manager_batch.action_approve_plan(due_id), due_id)
        self.assertEqual(manager_batch.state, "approved")
        self.assertEqual(manager_plan.state, "approved")
        self.assertEqual(manager_plan.approved_by, self.manager)
        self.assertEqual(manager_batch.env["allocation.plan"].browse(fifo_id).state, "superseded")
        with self.assertRaises(UserError):
            manager_batch.action_approve_plan(fifo_id)

        # 审批带来的快照逐行保留，拿到普通 ORM 写入口也不能改历史。
        frozen = {
            row.reference: (row.quantity, row.allocated_qty, row.shortage)
            for row in manager_plan.line_ids
        }
        self.assertEqual(frozen, {
            "SO-A": (60, 0, 60), "SO-B": (60, 60, 0), "SO-C": (40, 40, 0),
        })
        # 地址簿可继续编辑。审批展示用已经存下的客户名，避免旧报表静默变化。
        frozen_rows = manager_batch.get_workbench()["rows"]
        original_name = self.customer.name
        self.customer.name = "审批后的客户新名称"
        self.assertEqual(manager_batch.get_workbench()["rows"], frozen_rows)
        self.assertTrue(all(line.partner_name == original_name for line in manager_plan.line_ids))
        with self.assertRaises(UserError):
            batch.write({"available_qty": 1})
        with self.assertRaises(UserError):
            batch.demand_ids[0].write({"quantity": 1})
        with self.assertRaises(UserError):
            batch.demand_ids[0].unlink()
        with self.assertRaises(UserError):
            self._create_demand(batch, "TOO-LATE", 5, 1, 5)
        with self.assertRaises(AccessError):
            manager_plan.line_ids[0].write({"allocated_qty": 99})
        self.assertEqual(manager_batch.get_workbench()["batch"]["state"], "approved")
