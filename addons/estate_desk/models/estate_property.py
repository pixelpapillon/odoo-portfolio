from odoo import _, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import SQL


VISIT_MODEL = "estate.property.visit"
OFFER_MODEL = "estate.property.offer"
AGENDA_LIMIT = 6
# 这些半开区间让每条已预约记录只进入一个队列，刚开始和刚结束都有唯一归属。
VISIT_QUEUES = (
    ("upcoming", (("start_at", ">"),)),
    ("ongoing", (("start_at", "<="), ("end_at", ">"))),
    ("overdue", (("end_at", "<="),)),
)
# SQL 操作符是固定的程序文本。领域值由 SQL 对象作为绑定参数传递。
SQL_TIME_OPERATORS = {">": SQL(">"), "<=": SQL("<=")}


class EstateProperty(models.Model):
    # 仅声明 _inherit 就会扩展业务 addon 已登记的模型。
    _inherit = "estate.property"

    def _check_estate_desk_access(self):
        if not self.env.user.has_group("estate_practice.group_estate_agent"):
            raise AccessError(_("The estate desk is available to agents and managers."))

    @api.model
    def get_estate_desk_snapshot(self):
        """用当前账号的权限与同一 UTC 时间生成一轮工作台快照。"""
        self._check_estate_desk_access()
        return self._estate_desk_snapshot(fields.Datetime.now())

    @api.model
    def _estate_desk_snapshot(self, captured_at):
        team_scope = self.env.user.has_group("estate_practice.group_estate_manager")
        owner = [] if team_scope else [("agent_id", "=", self.env.uid)]
        scheduled = [*owner, ("state", "=", "scheduled")]
        visit = self.env[VISIT_MODEL]
        offer = self.env[OFFER_MODEL]
        cutoff = fields.Datetime.to_string(captured_at)
        visit_counts = self._count_visit_queues(visit, scheduled, captured_at)
        queues = [
            {
                "key": key,
                "model": VISIT_MODEL,
                "domain": scheduled + [(field, operator, cutoff) for field, operator in criteria],
                "count": count,
            }
            for (key, criteria), count in zip(VISIT_QUEUES, visit_counts, strict=True)
        ]
        offer_domain = [*owner, ("state", "=", "submitted")]
        queues.append({
            "key": "offer",
            "model": OFFER_MODEL,
            "domain": offer_domain,
            "count": offer.search_count(offer_domain),
        })
        # 预览使用同一份待带看筛选。等时刻时以 ID 排序，结果可复现。
        visits = visit.search_read(
            queues[0]["domain"], ["name", "property_id", "start_at"], order="start_at asc, id asc", limit=AGENDA_LIMIT,
        )
        return {"captured_at": cutoff, "team_scope": team_scope, "queues": queues, "visits": visits}

    @api.model
    def _count_visit_queues(self, visit, domain, captured_at):
        # _search 在生成 SQL 前执行模型 ACL，并把访问规则应用到候选记录集。
        scoped_query = visit._search(domain)
        visit.check_field_access_rights("read", ["start_at", "end_at"])
        columns = {
            name: SQL.identifier(visit._table, name, to_flush=visit._fields[name])
            for name in ("start_at", "end_at")
        }
        # 每个计数只对 ORM 已授权的行做条件聚合。SQL 与列表域使用同一组区间定义。
        aggregates = [
            SQL("COUNT(*) FILTER (WHERE %s)", SQL(" AND ").join(
                SQL("%s %s %s", columns[name], SQL_TIME_OPERATORS[operator], captured_at)
                for name, operator in criteria
            ))
            for _key, criteria in VISIT_QUEUES
        ]
        return self.env.execute_query(scoped_query.select(*aggregates))[0]

    def action_open_estate_desk(self):
        # 当前按钮来自一条房源，记录 ID 仍需按当前会话权限检查。
        self.ensure_one()
        self.check_access("read")
        # 界面 groups 控制按钮显示。方法也确认调用者属于经纪或继承其权限的主管。
        self._check_estate_desk_access()
        # 按 XML ID 取回已登记的客户端动作描述，底层记录数字不依赖数据库。
        return self.env["ir.actions.actions"]._for_xml_id("estate_desk.estate_desk_action")
