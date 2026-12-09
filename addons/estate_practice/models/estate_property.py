from math import isfinite
import re

# api 提供计算、约束和 onchange 装饰器；fields 定义 ORM 字段。
from odoo import _, api, fields, models
# AccessError 用于角色不足；UserError 用于业务流程不能继续。
from odoo.exceptions import AccessError, UserError, ValidationError
# SQL 帮助安全组合 ORM 自动生成的表名和查询参数。
from odoo.tools import SQL


class EstatePropertyType(models.Model):
    # 房产类型为独立字典表，供多条房产通过 Many2one 复用。
    _name = "estate.property.type"  # 作为类型关系字段的目标模型。
    _description = "Property Types"  # 显示在人可读的模型名称中。
    _order = "sequence, id"  # 支持列表拖动，序号相同时按 ID 固定次序。

    # 档案归档后仍保留历史关联。
    name = fields.Char(string="Type", required=True, translate=True)
    sequence = fields.Integer(string="Display Order", default=10)  # 列表拖动柄保存新的字典次序。
    active = fields.Boolean(default=True)  # 默认显示，可用 Odoo 标准归档机制隐藏。


class EstatePropertyTag(models.Model):
    # 标签可被多套房产使用，每套房产也能选择多个标签。
    _name = "estate.property.tag"  # 作为多对多标签字段的目标模型。
    _description = "Property Tags"  # 显示在人可读的模型名称中。
    _order = "name, id"  # 按名称排序，同名时按 ID 固定次序。

    # 颜色由 many2many_tags 小组件读取。
    name = fields.Char(string="Tag", required=True, translate=True)
    color = fields.Integer(string="Color")  # 保存标签选择的颜色编号。


class EstateProperty(models.Model):
    # 保留旧模型名，升级时原 estate_property 表和记录继续使用。
    _name = "estate.property"  # ORM 技术模型名与旧库兼容。
    _description = "Properties"  # 在技术菜单和提示中使用这个名称。
    _order = "id desc"  # 默认先展示最新建立的档案。
    _check_company_auto = True

    # 以下 12 个字段延续基础练习，英文字段名与原数据库一致。
    name = fields.Char(string="Property Name", required=True)  # 用于列表和关系字段显示。
    description = fields.Text(string="Description")  # 存放能够换行的房产详情。
    postcode = fields.Char(string="Postal Code")  # 保留可能存在的前导零。
    date_availability = fields.Date(string="Available From", copy=False)  # 复制房产时要重新确定可用日期。
    expected_price = fields.Float(string="Expected Price", required=True)  # 保存业主的价格预期。
    selling_price = fields.Float(string="Selling Price", readonly=True, copy=False)  # 成交时由已接受报价写入。
    bedrooms = fields.Integer(string="Bedrooms", default=3)  # 保存卧室数量，沿用旧默认。
    living_area = fields.Integer(string="Living Area (m²)")  # 保存实测室内面积。
    facades = fields.Integer(string="Facades", default=4)  # 保存可采光的朝向数量。
    garden = fields.Boolean(string="Garden", default=True)  # 决定花园字段与计算是否适用。
    garden_orientation = fields.Selection(
        [("north", "North"), ("south", "South"), ("east", "East"), ("west", "West")],
        string="Garden Orientation",  # 用固定选项值存储四种朝向。
    )
    active = fields.Boolean(default=True)  # 默认显示，可用 Odoo 标准归档机制隐藏。

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True, ondelete="restrict",
    )
    # 内部负责人既是业务关联，也用于经纪人的记录规则。
    agent_id = fields.Many2one(
        "res.users", string="Agent", default=lambda self: self.env.user,
        index=True, ondelete="restrict", check_company=True,
        domain="[('share', '=', False), ('company_ids', 'in', [company_id])]",
    )
    # 类型和客户是单选关系，分别指向自定义字典表和 Odoo 联系人。
    property_type_id = fields.Many2one("estate.property.type", string="Property Types", ondelete="restrict")  # 仍被使用的类型不可删除。
    customer_id = fields.Many2one("res.partner", string="Owner", ondelete="restrict", check_company=True)  # 业主沿用内置联系人数据。
    # 房产和标签是双向多对多关系。
    tag_ids = fields.Many2many("estate.property.tag", string="Tag")  # 支持多个标签共同筛选。
    # One2many 通过子模型上的 property_id 反查，子表保存外键。
    visit_ids = fields.One2many("estate.property.visit", "property_id", string="Visits")  # 反查该房产的预约。
    offer_ids = fields.One2many("estate.property.offer", "property_id", string="Offers", copy=False)  # 报价归属原房产，复制时不带过去。
    # 成交报价只能由接受报价按钮写入；ondelete restrict 保存成交依据。
    accepted_offer_id = fields.Many2one(
        "estate.property.offer", string="Accepted Offer", readonly=True, copy=False, ondelete="restrict", check_company=True,
    )
    # 买方来自成交报价；customer_id 继续表示原业主，升级保留既有字段语义。
    buyer_id = fields.Many2one(related="accepted_offer_id.buyer_id", string="Buyer")
    # 每个报价事务写这一列，使较旧的审核事务可以刷新 PostgreSQL 快照。
    offer_revision = fields.Integer(default=0, readonly=True, copy=False)
    # 所有切换经服务器动作执行，readonly 也给表单清晰的视觉提示。
    state = fields.Selection(
        [("draft", "Draft"), ("listed", "Listed"), ("offer_accepted", "Offer Accepted"),
         ("sold", "Sold"), ("cancelled", "Cancelled")],
        string="Status", default="draft", required=True, readonly=True, copy=False, index=True,
    )
    # 面积的依赖与 inverse 演示了怎样读出结果并反推基础字段。
    garden_area = fields.Integer(string="Garden Area (m²)")  # 作为总面积的第二个输入。
    total_area = fields.Integer(
        string="Total Area (m²)", compute="_compute_total_area", inverse="_inverse_total_area", store=True,
    )
    # 已提交和已接受报价才计入最高有效报价。
    highest_offer = fields.Float(string="Highest Valid Offer", compute="_compute_highest_offer", store=True)
    # 状态按钮所需的数量由当前有权限访问的预约和报价记录决定。
    visit_count = fields.Integer(string="Number of Visits", compute="_compute_child_counts")
    offer_count = fields.Integer(string="Number of Offers", compute="_compute_child_counts")

    # 禁止通过直接 ORM 写入代替流程动作。
    _workflow_fields = frozenset({"state", "selling_price", "accepted_offer_id", "buyer_id", "offer_revision", "highest_offer"})
    # 数据库约束确保 RPC、导入和代码写入都不能产生负面积或无效价格。
    _sql_constraints = [
        ("estate_expected_price_positive", "CHECK (expected_price > 0)", "Enter an expected price greater than zero."),
        ("estate_areas_nonnegative", "CHECK (living_area >= 0 AND garden_area >= 0)", "Area cannot be negative."),
    ]

    @api.depends("living_area", "garden", "garden_area")  # 三个基础字段变化时重新计算。
    def _compute_total_area(self):
        for property_record in self:
            # 关闭花园后，即使旧记录尚有花园面积，也只计室内面积。
            garden_area = property_record.garden_area if property_record.garden else 0
            property_record.total_area = property_record.living_area + garden_area  # 把两个组成部分合成总面积。

    def _inverse_total_area(self):
        for property_record in self:
            # 手工填写总面积时固定花园面积，反推出室内面积。
            garden_area = property_record.garden_area if property_record.garden else 0
            if property_record.total_area < garden_area:  # 阻止反推出负的室内面积。
                raise ValidationError(_("Total area must be at least the garden area."))
            property_record.living_area = property_record.total_area - garden_area  # 总面积减去已知花园面积。

    @api.depends("offer_ids", "offer_ids.price", "offer_ids.state")
    def _compute_highest_offer(self):
        persisted = self.filtered("id")
        # 聚合在数据库执行，每套房产只返回一条最高有效报价。
        highest_by_property = dict(self.env["estate.property.offer"]._read_group(
            [("property_id", "in", persisted.ids), ("state", "in", ("submitted", "accepted"))],
            ["property_id"], ["price:max"],
        )) if persisted else {}
        # Explicit private recomputes use the same protected field assignment as scheduled ORM recomputes.
        with self.env.protecting((self._fields["highest_offer"],), persisted):
            for property_record in persisted:
                property_record.highest_offer = highest_by_property.get(property_record, 0.0)
        for property_record in self - persisted:
            # onchange 伪记录的明细还未写入数据库，必须使用表单缓存。
            active_offers = property_record.offer_ids.filtered(lambda offer: offer.state in ("submitted", "accepted"))
            property_record.highest_offer = max(active_offers.mapped("price"), default=0.0)

    @api.depends("visit_ids", "offer_ids")
    @api.depends_context("uid", "company")
    def _compute_child_counts(self):
        persisted = self.filtered("id")
        visit_counts, offer_counts = ({}, {})
        if persisted:
            domain = [("property_id", "in", persisted.ids)]
            # ORM 先应用当前用户记录规则，再对两类明细各跑一次分组计数。
            visit_counts = dict(self.env["estate.property.visit"]._read_group(domain, ["property_id"], ["__count"]))
            offer_counts = dict(self.env["estate.property.offer"]._read_group(domain, ["property_id"], ["__count"]))
        for property_record in persisted:
            property_record.visit_count = visit_counts.get(property_record, 0)
            property_record.offer_count = offer_counts.get(property_record, 0)
        for property_record in self - persisted:
            property_record.visit_count = len(property_record.visit_ids)
            property_record.offer_count = len(property_record.offer_ids)

    @api.constrains("expected_price")
    def _check_finite_expected_price(self):
        # PostgreSQL 的正数约束允许非有限值；业务金额还须限制为有限数字。
        if any(not isfinite(property_record.expected_price) for property_record in self):
            raise ValidationError(_("The expected price must be a finite number."))

    @api.onchange("garden")  # 勾选框的临时变化会更新相邻输入项。
    def _onchange_garden(self):
        # onchange 只改变表单的暂存值，最终数据在保存时写入。
        if not self.garden:
            self.garden_area = 0  # 取消花园后清掉表单暂存面积。
            self.garden_orientation = False  # 无花园时不保留表单上的朝向。
        elif not self.garden_orientation:
            self.garden_orientation = "north"  # 启用花园且未选择朝向时给出预选。

    @api.model  # 方法只依赖模型环境，不要求选中记录。
    def _is_estate_manager(self):
        # 明确检查真实用户组；系统超级用户继续能安装和维护模块。
        return self.env.is_superuser() or self.env.user.has_group("estate_practice.group_estate_manager")

    @api.model  # 方法只依赖模型环境，不要求选中记录。
    def _check_estate_manager(self):
        # 按钮是否在浏览器显示不会代替服务端角色检查。
        if not self._is_estate_manager():
            raise AccessError(_("Only an estate manager can perform this action."))

    @api.model_create_multi  # 使用支持批量创建的 Odoo 接口。
    def create(self, vals_list):
        self.check_access("create")
        defaults = self.default_get(["agent_id", "company_id"])  # 提取经纪人字段的上下文默认值。
        prepared = []  # 依次收集校验过的待创建记录。
        for values in vals_list:
            # 普通经纪人只能创建分配给自己的档案。
            agent_id = values.get("agent_id", defaults.get("agent_id"))  # 判断本次新房产真正会归属哪位经纪人。
            if agent_id != self.env.uid and not self._is_estate_manager():  # 只有经理能代表别人建立房产。
                raise AccessError(_("You can create properties assigned to yourself."))
            # 包括上下文默认值在内，所有新档案都从草稿开始。
            if values.get("state", "draft") != "draft" or self._workflow_fields.intersection(values.keys() - {"state"}):
                raise UserError(_("Create a draft, then use the available actions to change its status."))
            company_id = values.get("company_id", defaults.get("company_id"))
            if company_id not in self.env.companies.ids:
                raise AccessError(_("Assign the property to one of your active companies."))
            prepared.append(dict(values, agent_id=agent_id, company_id=company_id, state="draft",
                                 selling_price=0.0, accepted_offer_id=False, buyer_id=False,
                                 offer_revision=0, highest_offer=0.0))
        return super().create(prepared)  # 让 ORM 统一执行入库、约束和字段重算。

    def write(self, values):
        # 先遵循 ACL 与记录规则，再判断业务字段和角色。
        self.check_access("write")  # 先执行 Odoo 自带的模型权限和记录级检查。
        if self._workflow_fields.intersection(values):  # 检查本次变更是否包含系统管理的字段。
            raise UserError(_("Use the property actions to change its status or sale information."))
        if "company_id" in values and any(record.company_id.id != values["company_id"] for record in self):
            raise UserError(_("The company of an existing property cannot be changed."))
        if "agent_id" in values and any(record.agent_id.id != values["agent_id"] for record in self):
            self._check_estate_manager()  # 在服务端确认当前账号有经理组。
        return super().write(values)  # 按 ORM 标准路径保存允许的普通字段。

    @api.ondelete(at_uninstall=False)  # 卸载模块时跳过这项业务删除限制。
    def _unlink_draft_properties(self):
        # 使用和挂牌动作相同的行锁检查可删除状态。
        self._lock_workflow()
        if any(property_record.state != "draft" for property_record in self):
            raise UserError(_("Delete draft properties only."))

    def _lock_workflow(self):
        # 同一房产的状态变更与报价审核共享此锁；按 ID 排序便于批量操作。
        self.check_access("write")  # 先执行 Odoo 自带的模型权限和记录级检查。
        if not self:  # 空记录集不执行 SQL 锁查询。
            return
        self.flush_recordset(["state", "agent_id", "accepted_offer_id", "company_id"])  # 锁定前将当前事务内相关缓存改动刷入数据库。
        self.env.cr.execute(SQL(
            "SELECT id FROM %s WHERE id IN %s ORDER BY id FOR UPDATE",
            SQL.identifier(self._table), tuple(self.ids),  # 标识符与记录 ID 分开参数化。
        ))
        # 加锁后读新状态，避免请求使用加锁前缓存的值。
        self.invalidate_recordset(["state", "agent_id", "accepted_offer_id", "company_id"])
        self.check_access("write")  # 先执行 Odoo 自带的模型权限和记录级检查。

    def _touch_workflow_revision(self):
        # 仅在持有父房产行锁后调用。修改物理行版本，强制旧事务重试整个快照。
        if self:
            self.flush_recordset(["offer_revision"])
            self.env.cr.execute(SQL(
                "UPDATE %s SET offer_revision = COALESCE(offer_revision, 0) + 1 WHERE id IN %s",
                SQL.identifier(self._table), tuple(self.ids),
            ))
            self.invalidate_recordset(["offer_revision"], flush=False)

    def _set_workflow_state(self, expected_state, target_state, **values):
        # 私有的状态写入入口由已通过角色检查的业务方法调用。
        self._lock_workflow()  # 同一套房产的流转依次获得事务锁。
        if any(property_record.state not in expected_state for property_record in self):  # 整批房产都通过前置状态才允许保存。
            raise UserError(_("The current property status does not allow this action."))
        return super().write(dict(values, state=target_state))  # 私有入口令附带成交字段与新状态一起生效。

    def action_list(self):
        # 经纪人可发布自己负责的草稿。
        return self._set_workflow_state(("draft",), "listed")

    def _request_receipt(self, operation, request_id, offer=False):
        """Find a committed repeat after the caller has checked access and locked the property."""
        if request_id is None:
            return False
        self.ensure_one()
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", request_id):
            raise ValidationError(_("Invalid workflow request ID."))
        # Receipt lookup/write receives an empty context before privilege elevation.
        receipts = self.env["estate.workflow.request"].with_context({}).sudo()
        receipt = receipts.search([("property_id", "=", self.id), ("request_key", "=", request_id)], limit=1)
        if receipt and (
            receipt.operation != operation or receipt.actor_id.id != self.env.uid
            or receipt.offer_id.id != (offer.id if offer else False)
        ):
            raise UserError(_("This request ID was already used for a different operation."))
        return receipt

    def _save_request_receipt(self, operation, request_id, offer=False):
        if request_id is not None:
            self.env["estate.workflow.request"].with_context({}).sudo().create({
                "property_id": self.id, "operation": operation, "actor_id": self.env.uid,
                "request_key": request_id, "offer_id": offer.id if offer else False,
            })
            # Replaying an already-final outcome can still add a receipt.
            self._touch_workflow_revision()

    def _finish_property(self, source_states, target, request_id):
        self._check_estate_manager()
        self._lock_workflow()
        operation = "cancel" if target == "cancelled" else target
        if self._request_receipt(operation, request_id):
            return True
        remaining = self.filtered(lambda property_record: property_record.state != target)
        if any(property_record.state not in source_states for property_record in remaining):
            raise UserError(_("The current property status does not allow this action."))
        if target == "sold" and any(
            property_record.accepted_offer_id.state != "accepted"
            or property_record.accepted_offer_id.property_id != property_record
            or property_record.accepted_offer_id.price != property_record.selling_price
            or not isfinite(property_record.selling_price)
            or property_record.selling_price <= 0
            for property_record in remaining
        ):
            raise UserError(_("Verify the accepted offer before marking the property sold."))
        if remaining:
            self.env["estate.property.visit"]._cancel_active_for_properties(remaining)
            if target == "cancelled":
                self.env["estate.property.offer"]._reject_active_for_properties(remaining)
            super(EstateProperty, remaining).write({"state": target})
        self._save_request_receipt(operation, request_id)
        return True

    def action_mark_sold(self, request_id=None):
        # 保留已完成看房，关闭计划中的预约；获胜报价和成交金额已在接受时锁定。
        return self._finish_property(("offer_accepted",), "sold", request_id)

    def action_cancel(self, request_id=None):
        # 取消草稿或挂牌房产，保留历史记录并关闭未完成的预约和报价。
        return self._finish_property(("draft", "listed"), "cancelled", request_id)

    def _open_child_records(self, action_xml_id):
        # 仅一套房产可作为本次窗口动作的筛选条件和新建默认值。
        self.ensure_one()  # 智能按钮只从一套当前房产进入。
        self.check_access("read")  # 通过服务器检查房产是否属于本人的访问范围。
        action = self.env["ir.actions.actions"]._for_xml_id(action_xml_id)  # 用稳定外部 ID 取窗口动作。
        action["domain"] = [("property_id", "=", self.id)]  # 过滤属于当前房产的子记录。
        action["context"] = dict(self.env.context, default_property_id=self.id)  # 从此窗口新建时预填房产。
        return action  # 由 Web 客户端继续打开数据库中的窗口动作。

    def action_open_visits(self):
        # 智能按钮进入当前房产的预约列表。
        return self._open_child_records("estate_practice.estate_visit_action")

    def action_open_offers(self):
        # 智能按钮进入当前房产的报价列表。
        return self._open_child_records("estate_practice.estate_offer_action")
