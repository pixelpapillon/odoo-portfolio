from datetime import datetime, timedelta

from psycopg2.errors import UniqueViolation

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user


class TestEstatePractice(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # 两位经纪人和一位经理用于验证权限可累加又能隔离不同负责人的记录。
        cls.agent = new_test_user(cls.env, login="estate_test_agent", groups="estate_practice.group_estate_agent")
        cls.other_agent = new_test_user(
            cls.env, login="estate_test_other", groups="estate_practice.group_estate_agent",
        )
        cls.manager = new_test_user(
            cls.env, login="estate_test_manager", groups="estate_practice.group_estate_manager",
        )
        cls.staff = new_test_user(cls.env, login="estate_test_staff", groups="base.group_user")
        # 单独创建测试客户，避免引用实际练习库中的记录。
        cls.buyer = cls.env["res.partner"].create({"name": "测试报价客户"})
        cls.property_model = cls.env["estate.property"]
        cls.visit_model = cls.env["estate.property.visit"]
        cls.offer_model = cls.env["estate.property.offer"]
        cls.visit_start = datetime(2030, 1, 2, 9, 0)

    def _make_listed_property(self, user, name):
        # 从普通经纪人实际允许的创建、挂牌入口准备数据。
        record = self.property_model.with_user(user).create({"name": name, "expected_price": 550000})
        record.action_list()
        return record

    def _make_offer(self, user, property_record, price):
        # 测试走公开 ORM 接口，不用 sudo 绕过业务及记录权限。
        return self.offer_model.with_user(user).create({
            "property_id": property_record.id,
            "buyer_id": self.buyer.id,
            "price": price,
        })

    def test_agent_isolation_and_manager_reassignment(self):
        own = self._make_listed_property(self.agent, "经纪人甲房产")
        other = self._make_listed_property(self.other_agent, "经纪人乙房产")
        records = [("id", "in", (own | other).ids)]
        # ACL 为内部普通用户关闭访问，Record Rule 只保留经纪人自己的记录。
        with self.assertRaises(AccessError):
            self.property_model.with_user(self.staff).search_count(records)
        self.assertEqual(self.property_model.with_user(self.agent).search(records), own)
        self.assertEqual(self.property_model.with_user(self.manager).search_count(records), 2)

        # 修改承担人与在他人房产录入报价均不得绕过服务器权限。
        with self.assertRaises(AccessError):
            own.agent_id = self.other_agent
        with self.assertRaises(AccessError):
            self._make_offer(self.agent, other, 440000)
        with self.assertRaises(AccessError):
            self.property_model.with_user(self.agent).create({
                "name": "错误分配", "agent_id": self.other_agent.id, "expected_price": 1,
            })

        # 经理改派后，旧负责人失去可见性，子记录的负责人也随之更新。
        offer = self._make_offer(self.agent, own, 420000)
        own.with_user(self.manager).agent_id = self.other_agent
        self.assertFalse(self.property_model.with_user(self.agent).search([("id", "=", own.id)]))
        self.assertEqual(offer.with_user(self.other_agent).agent_id, self.other_agent)
        with self.assertRaises(AccessError):
            offer.read(["price"])

    def test_offer_workflow_and_one_acceptance(self):
        property_record = self._make_listed_property(self.agent, "测试成交房产")
        first = self._make_offer(self.agent, property_record, 510000)
        second = self._make_offer(self.agent, property_record, 530000)
        draft = self._make_offer(self.agent, property_record, 580000)
        self.assertEqual(property_record.highest_offer, 0)
        (first | second).action_submit()
        self.assertEqual(property_record.highest_offer, second.price)
        self.assertEqual(property_record.offer_count, 3)

        # 同样的后端动作对非经理用户和非法 draft 流转均应拒绝。
        with self.assertRaises(AccessError):
            first.action_accept()
        with self.assertRaises(UserError):
            first.write({"state": "accepted"})
        with self.assertRaises(UserError):
            draft.with_user(self.manager).action_accept()

        # 故意接受价格较低的已提交报价，验证其他报价不再有效。
        first.with_user(self.manager).action_accept()
        self.assertEqual(first.state, "accepted")
        self.assertEqual(second.state, "rejected")
        self.assertEqual(draft.state, "rejected")
        self.assertEqual(property_record.accepted_offer_id, first)
        self.assertEqual(property_record.buyer_id, self.buyer)
        self.assertEqual(property_record.selling_price, 510000)
        self.assertEqual(property_record.highest_offer, 510000)

        with self.assertRaises(UserError):
            second.with_user(self.manager).action_accept()
        with self.assertRaises(UserError):
            self._make_offer(self.agent, property_record, 600000)
        with self.assertRaises(AccessError):
            property_record.action_mark_sold()
        property_record.with_user(self.manager).action_mark_sold()
        self.assertEqual(property_record.state, "sold")

    def test_area_calculation_and_visit_flow(self):
        property_record = self._make_listed_property(self.agent, "测试面积与预约")
        # 可逆字段从室内加花园面积算得；写回总面积会调整室内面积。
        property_record.write({"living_area": 95, "garden_area": 12})
        self.assertEqual(property_record.total_area, 107)
        property_record.total_area = 122
        self.assertEqual(property_record.living_area, 110)
        with self.assertRaises(ValidationError):
            with self.env.cr.savepoint():
                property_record.total_area = 5

        values = {"name": "测试看房", "property_id": property_record.id, "start_at": self.visit_start}
        # 无效时间应被数据库写入前的服务端业务校验驳回。
        with self.assertRaises(ValidationError):
            with self.env.cr.savepoint():
                self.visit_model.with_user(self.agent).create(dict(values, end_at=self.visit_start))
        visit = self.visit_model.with_user(self.agent).create(values)
        self.assertEqual(visit.end_at, self.visit_start + timedelta(hours=1))
        self.assertEqual(visit.agent_id, self.agent)
        self.assertEqual(property_record.visit_count, 1)
        # 智能按钮使用这个 domain 和默认值，能直接为该房产新建预约。
        window_action = property_record.action_open_visits()
        self.assertEqual(window_action["domain"], [("property_id", "=", property_record.id)])
        self.assertEqual(window_action["context"]["default_property_id"], property_record.id)
        with self.assertRaises(AccessError):
            visit.with_user(self.other_agent).action_mark_done()
        visit.action_mark_done()
        self.assertEqual(visit.state, "done")
        with self.assertRaises(UserError):
            visit.action_cancel()

    def test_aggregates_follow_state_and_handle_unsaved_form(self):
        owned = self._make_listed_property(self.agent, "有报价房产")
        empty = self._make_listed_property(self.other_agent, "无报价房产")
        cheaper = self._make_offer(self.agent, owned, 500000)
        rejected = self._make_offer(self.agent, owned, 550000)
        draft = self._make_offer(self.agent, owned, 650000)
        (cheaper | rejected).action_submit()
        rejected.with_user(self.manager).action_reject()
        draft.unlink()
        self.visit_model.with_user(self.agent).create({
            "name": "计数预约", "property_id": owned.id, "start_at": self.visit_start,
        })

        # 以经理批量查实表，再以经纪人查询单套房产，结果与权限一致。
        persisted = (owned | empty).with_user(self.manager)
        persisted._compute_child_counts()
        persisted._compute_highest_offer()
        self.assertEqual([(record.visit_count, record.offer_count, record.highest_offer) for record in persisted], [
            (1, 2, 500000), (0, 0, 0),
        ])
        self.assertEqual(owned.offer_count, 2)
        self.assertEqual(owned.highest_offer, 500000)

        # 未写入数据库的 onchange 记录必须从 ORM 暂存关系计算。
        temporary = self.property_model.new({"offer_ids": [Command.create({"price": 12, "state": "submitted"})]})
        self.assertEqual(temporary.offer_count, 1)
        self.assertEqual(temporary.highest_offer, 12)

    def test_database_uniqueness_rolls_back_independent_write(self):
        property_record = self._make_listed_property(self.agent, "重复成交数据库回归")
        first = self._make_offer(self.agent, property_record, 500000)
        second = self._make_offer(self.agent, property_record, 550000)
        (first | second).action_submit()
        first.with_user(self.manager).action_accept()
        self.env.flush_all()

        # 用独立保存点检查 DDL 不变量；异常后待选记录和价格仍原样保留。
        with self.assertRaises(UniqueViolation) as caught, self.env.cr.savepoint():
            self.env.cr.execute("UPDATE estate_property_offer SET state = 'accepted' WHERE id = %s", [second.id])
        self.assertEqual(caught.exception.diag.constraint_name, "estate_property_offer_one_accepted_idx")
        self.assertEqual(second.state, "rejected")
        self.assertEqual(property_record.selling_price, first.price)

    def test_prices_must_be_finite(self):
        property_record = self._make_listed_property(self.agent, "无效金额数据回归")
        for raw_value in (float("inf"), float("nan")):
            with self.subTest(raw_value=raw_value):
                with self.assertRaises(ValidationError), self.env.cr.savepoint():
                    property_record.expected_price = raw_value
                with self.assertRaises(ValidationError), self.env.cr.savepoint():
                    self._make_offer(self.agent, property_record, raw_value)
        self.assertEqual(property_record.expected_price, 550000)
        self.assertFalse(property_record.offer_ids)
