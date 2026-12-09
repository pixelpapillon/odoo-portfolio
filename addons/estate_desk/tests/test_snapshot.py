from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, new_test_user


class TestEstateDeskSnapshot(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cutoff = datetime(2030, 1, 2, 9)
        cls.hour = timedelta(hours=1)
        cls.agent = new_test_user(cls.env, login="desk_agent_a", groups="estate_practice.group_estate_agent")
        cls.peer = new_test_user(cls.env, login="desk_agent_b", groups="estate_practice.group_estate_agent")
        cls.manager = new_test_user(cls.env, login="desk_manager", groups="estate_practice.group_estate_manager")
        cls.staff = new_test_user(cls.env, login="desk_staff", groups="base.group_user")
        cls.buyer = cls.env["res.partner"].create({"name": "工作台测试客户"})
        cls.property_model = cls.env["estate.property"]
        cls.visit_model = cls.env["estate.property.visit"]
        cls.own = cls._property(cls.agent, "经纪 A 房产")
        cls.other = cls._property(cls.peer, "经纪 B 房产")

    @classmethod
    def _property(cls, user, name):
        house = cls.property_model.with_user(user).create({"name": name, "expected_price": 100})
        house.action_list()
        return house

    def _visits(self, house, periods):
        return self.visit_model.with_user(house.agent_id).create([
            {"name": title, "property_id": house.id, "start_at": start, "end_at": end}
            for title, start, end in periods
        ])

    def _snapshot(self, user, timezone="UTC"):
        with patch.object(fields.Datetime, "now", return_value=self.cutoff):
            return self.property_model.with_user(user).with_context(tz=timezone).get_estate_desk_snapshot()

    def _assert_counts(self, snapshot, user, expected):
        actual = {}
        for queue in snapshot["queues"]:
            actual[queue["key"]] = queue["count"]
            model = self.env[queue["model"]].with_user(user)
            self.assertEqual(queue["count"], model.search_count(queue["domain"]))
        self.assertEqual(actual, expected)

    def test_role_scope_boundaries_and_drilldown(self):
        future, started, ended, done = self._visits(self.own, [
            ("未开始", self.cutoff + self.hour, self.cutoff + 2 * self.hour),
            ("恰好开始", self.cutoff, self.cutoff + self.hour),
            ("恰好结束", self.cutoff - self.hour, self.cutoff),
            ("已处理", self.cutoff - 2 * self.hour, self.cutoff - self.hour),
        ])
        done.action_mark_done()
        self._visits(self.other, [("其他经纪未开始", self.cutoff + self.hour, self.cutoff + 2 * self.hour)])
        for house in (self.own, self.other):
            offer = self.env["estate.property.offer"].with_user(house.agent_id).create({
                "property_id": house.id, "buyer_id": self.buyer.id, "price": 110,
            })
            offer.action_submit()

        own = self._snapshot(self.agent, "Asia/Shanghai")
        self.assertEqual(own["captured_at"], "2030-01-02 09:00:00")
        self.assertFalse(own["team_scope"])
        self._assert_counts(own, self.agent, {"upcoming": 1, "ongoing": 1, "overdue": 1, "offer": 1})
        self.assertEqual([row["id"] for row in own["visits"]], [future.id])
        queues = {queue["key"]: queue for queue in own["queues"]}
        self.assertEqual(self.visit_model.with_user(self.agent).search(queues["ongoing"]["domain"]).id, started.id)
        self.assertEqual(self.visit_model.with_user(self.agent).search(queues["overdue"]["domain"]).id, ended.id)

        self._assert_counts(self._snapshot(self.peer), self.peer, {"upcoming": 1, "ongoing": 0, "overdue": 0, "offer": 1})
        team = self._snapshot(self.manager)
        self.assertTrue(team["team_scope"])
        self._assert_counts(team, self.manager, {"upcoming": 2, "ongoing": 1, "overdue": 1, "offer": 2})
        with self.assertRaises(AccessError):
            self._snapshot(self.staff)

    def test_preview_limit_stable_order_and_live_permissions(self):
        visits = self._visits(self.own, [
            (f"同一个时刻 {index}", self.cutoff + self.hour, self.cutoff + 2 * self.hour)
            for index in range(8)
        ])
        snapshot = self._snapshot(self.agent)
        queue = snapshot["queues"][0]
        self.assertEqual(queue["count"], 8)
        self.assertEqual([row["id"] for row in snapshot["visits"]], visits.ids[:6])
        # 列表沿用时间条件，记录归属和访问权限随当前数据库重新执行。
        self.own.with_user(self.manager).agent_id = self.peer
        self.assertEqual(self.visit_model.with_user(self.agent).search_count(queue["domain"]), 0)
        self.assertEqual(self._snapshot(self.peer)["queues"][0]["count"], 8)
