from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class EstatePropertyOffer(models.Model):
    # 报价是独立业务对象，每条只归属一套房产。
    _name = "estate.property.offer"  # 定义当前模块使用的报价技术模型。
    _description = "Offers"  # 供菜单、权限和提示辨认的名称。
    _check_company_auto = True
    _order = "price desc, id desc"  # 高价优先，金额相同时按最近记录排列。

    # 计算字段为搜索、引用和 Owl 队列提供可读且可存储的标题。
    name = fields.Char(string="Offer Name", compute="_compute_name", store=True)
    property_id = fields.Many2one(
        "estate.property", string="Property", required=True, index=True, ondelete="cascade", check_company=True,
    )
    buyer_id = fields.Many2one("res.partner", string="Buyer", required=True, ondelete="restrict", check_company=True)  # 引用现有客户并保护报价历史。
    company_id = fields.Many2one(related="property_id.company_id", store=True, index=True)
    agent_id = fields.Many2one(
        related="property_id.agent_id", string="Agent", store=True, index=True,
    )
    price = fields.Float(string="Offer Price", required=True)  # 作为成交价和最高有效报价的输入。
    state = fields.Selection(
        [("draft", "Draft"), ("submitted", "Submitted"),
         ("accepted", "Accepted"), ("rejected", "Rejected")],
        string="Status", default="draft", required=True, readonly=True, copy=False, index=True,
    )

    _sql_constraints = [
        ("estate_offer_price_positive", "CHECK (price > 0)", "The offer price must be greater than zero."),
    ]

    def init(self):
        # 数据库额外限制每套房产最多一条已接受报价，事务锁处理常见并发路径。
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS estate_property_offer_one_accepted_idx
                ON estate_property_offer (property_id) WHERE state = 'accepted'
        """)

    @api.constrains("price")
    def _check_finite_price(self):
        if any(not isfinite(offer.price) for offer in self):
            raise ValidationError(_("The offer price must be a finite number."))

    @api.depends("property_id.name", "buyer_id.name")  # 关联房产或报价人改名时重新生成标题。
    def _compute_name(self):
        for offer in self:
            # 使用可翻译的命名格式，显示房产和报价人。
            offer.name = _("%(property)s（%(buyer)s）",
                           property=offer.property_id.name or "",
                           buyer=offer.buyer_id.name or "")

    @api.model_create_multi  # 使用支持批量创建的 Odoo 接口。
    def create(self, vals_list):
        self.check_access("create")  # 先核实模型 ACL，避免预处理无权限的请求。
        default_property_id = self.default_get(["property_id"]).get("property_id")  # 接收从房产智能按钮进入时的默认房产。
        prepared = []  # 准备批量交给 ORM 的报价字典。
        for values in vals_list:
            if values.get("state", "draft") != "draft" or {"agent_id", "company_id"}.intersection(values):
                raise UserError(_("New offers must be drafts. The property determines the assigned agent."))
            prepared.append(dict(values, state="draft"))  # 显式固定初态，忽略越权的上下文预设。
        property_ids = [values.get("property_id", default_property_id) for values in prepared]  # 取得本批报价实际指向的房产。
        properties = self.env["estate.property"].browse([property_id for property_id in property_ids if property_id])  # 将 IDs 转为父模型记录集。
        properties._lock_workflow()  # 锁定同一房产，和该房产的成交等操作串行。
        if any(property_record.state != "listed" for property_record in properties):  # 报价只能加入仍在挂牌的房产。
            raise UserError(_("Create offers for listed properties only."))
        property_model = self.env["estate.property"]
        for values, property_id in zip(prepared, property_ids):
            property_record = property_model.browse(property_id)
            # Pin derived defaults to the authorized property, including partner/company rule checks.
            values.update(property_id=property_id, company_id=property_record.company_id.id,
                          agent_id=property_record.agent_id.id)
        offers = super().create(prepared)
        properties._touch_workflow_revision()
        return offers

    def _lock_and_read_workflow(self, operation="write"):
        # 业务按钮和草稿改动在同一房产锁下核实最新状态。
        self.check_access(operation)  # 按调用方传入的读写操作检查权限。
        properties = self.property_id  # 从报价行追到其关联房产记录集。
        properties._lock_workflow()  # 锁定同一房产，和该房产的成交等操作串行。
        self.invalidate_recordset(["state", "price"])  # 取得锁后放弃旧报价状态和金额缓存。
        self.check_access(operation)  # 按调用方传入的读写操作检查权限。
        return properties  # 后续阶段校验复用已锁定的房产。

    def write(self, values):
        properties = self._lock_and_read_workflow()  # 在本次业务事务中核查最新房产状态。
        if {"state", "property_id", "agent_id", "company_id"}.intersection(values):  # 防止导入或 RPC 直接绕过状态与归属控制。
            raise UserError(_("Use the offer actions to change status. The original offer determines its property and agent."))
        if any(offer.state != "draft" for offer in self) or any(
            property_record.state != "listed" for property_record in properties
        ):
            raise UserError(_("Edit draft offers for listed properties only."))
        result = super().write(values)
        properties._touch_workflow_revision()
        return result

    @api.ondelete(at_uninstall=False)  # 卸载模块时跳过这项业务删除限制。
    def _unlink_draft_offers(self):
        # 保留已进入审核流程的所有报价，支持事后回看。
        properties = self._lock_and_read_workflow("unlink")
        if any(offer.state != "draft" for offer in self):  # 已经送审的报价必须留下历史。
            raise UserError(_("Delete draft offers only."))
        # 在同一事务锁定并更新快照版本；之后删除失败时修订会一并回滚。
        properties._touch_workflow_revision()

    def action_submit(self):
        properties = self._lock_and_read_workflow()  # 在本次业务事务中核查最新房产状态。
        if any(offer.state != "draft" for offer in self) or any(
            property_record.state != "listed" for property_record in properties
        ):
            raise UserError(_("Submit draft offers for listed properties only."))
        result = super().write({"state": "submitted"})
        properties._touch_workflow_revision()
        return result

    def action_accept(self, request_id=None):
        # 单笔接受便于用户核对成交价，角色限定也在服务器执行。
        self.ensure_one()  # 每次接受动作只选择一笔报价。
        self.env["estate.property"]._check_estate_manager()  # 经理角色校验在服务端完成。
        property_record = self._lock_and_read_workflow()  # 使用父记录统一协调并发审核。
        if property_record._request_receipt("accept", request_id, self):
            return True
        if self.state == "accepted" and property_record.state in ("offer_accepted", "sold") and property_record.accepted_offer_id == self:
            property_record._save_request_receipt("accept", request_id, self)
            return True
        if self.state != "submitted" or property_record.state != "listed" or property_record.accepted_offer_id:  # 要求报价已送审，且房产仍挂牌、未选定成交报价。
            raise UserError(_("Accept submitted offers for listed properties that have no completed deal."))
        if not isfinite(self.price):
            raise ValidationError(_("The saved offer price is invalid. Reject it and enter a new offer."))

        # 原子地接受当前报价、关闭竞争报价，同时把审计依据写回房产。
        competitors = self.search([
            ("property_id", "=", property_record.id),
            ("id", "!=", self.id),
            ("state", "in", ("draft", "submitted")),
        ])
        super().write({"state": "accepted"})  # 将经理选择的报价记录为受理结果。
        super(EstatePropertyOffer, competitors).write({"state": "rejected"})  # 本事务关闭其他尚未处理的报价。
        property_record._set_workflow_state(
            ("listed",), "offer_accepted", selling_price=self.price, accepted_offer_id=self.id,  # 在房产上保留来源报价和实际成交价。
        )
        property_record._save_request_receipt("accept", request_id, self)
        return True  # 通知按钮调用者本次审核成功。

    def action_reject(self):
        # 挂牌中可拒绝单个送审报价；已取消房产也能关闭剩余待审记录。
        self.env["estate.property"]._check_estate_manager()  # 经理角色校验在服务端完成。
        properties = self._lock_and_read_workflow()  # 在检查送审状态前锁定所属房产。
        if any(offer.state != "submitted" for offer in self):
            raise UserError(_("Reject submitted offers only."))
        result = super().write({"state": "rejected"})
        properties._touch_workflow_revision()
        return result

    @api.model
    def _reject_active_for_properties(self, properties):
        # Property lifecycle holds the shared parent lock; historical rows stay readable.
        active = self.search([
            ("property_id", "in", properties.ids), ("state", "in", ("draft", "submitted")),
        ])
        return super(EstatePropertyOffer, active).write({"state": "rejected"})
