# timedelta 为看房新建表单提供一小时的初始时长。
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class EstatePropertyVisit(models.Model):
    # 每条预约归属一套房产，列表优先显示最近的预约。
    _name = "estate.property.visit"  # 包含房产外键的预约模型。
    _description = "看房预约"  # 供菜单、权限与提示辨认的名称。
    _order = "start_at desc, id desc"  # 新时段排在顶部，同一时段按 ID 区分。

    name = fields.Char(string="主题", required=True)  # 提供列表与表单可读标题。
    property_id = fields.Many2one(
        "estate.property", string="房产", required=True, index=True, ondelete="cascade",
    )
    customer_id = fields.Many2one("res.partner", string="预约客户", ondelete="restrict")  # 将客户对应到已有联系人。
    # 负责人从房产取得，store=True 使其可以分组并高效搜索。
    agent_id = fields.Many2one(
        related="property_id.agent_id", string="经纪人", store=True, index=True,
    )
    start_at = fields.Datetime(string="开始时间", default=fields.Datetime.now, required=True, index=True)  # 起始时刻参与排序和分组。
    end_at = fields.Datetime(
        string="结束时间", default=lambda self: fields.Datetime.now() + timedelta(hours=1), required=True,
    )
    notes = fields.Text(string="备注")  # 保存可换行的预约说明。
    state = fields.Selection(
        [("scheduled", "已预约"), ("done", "已完成"), ("cancelled", "已取消")],
        string="状态", default="scheduled", required=True, readonly=True, copy=False, index=True,
    )

    @api.onchange("start_at")  # 只为互动表单提供结束时间建议。
    def _onchange_start_at(self):
        # 用户后移开始时间时，将失效的结束时间调整为一小时后。
        if self.start_at and (not self.end_at or self.end_at <= self.start_at):
            self.end_at = self.start_at + timedelta(hours=1)  # 预填一小时的建议结束时间。

    @api.constrains("start_at", "end_at")  # 任一端点被写入时重新校验时间顺序。
    def _check_visit_period(self):
        for visit in self:
            # 服务端约束同样适用于导入、Shell 和 RPC。
            if visit.end_at <= visit.start_at:
                raise ValidationError(_("看房结束时间必须晚于开始时间。"))

    @api.model_create_multi  # 使用支持批量创建的 Odoo 接口。
    def create(self, vals_list):
        self.check_access("create")  # 先核实模型 ACL，避免预处理无权限的请求。
        defaults = self.default_get(["property_id", "start_at"])  # 综合智能按钮及 ORM 的默认值。
        prepared = []  # 收集已规范化的创建字典。
        for values in vals_list:
            if values.get("state", "scheduled") != "scheduled" or "agent_id" in values:
                raise UserError(_("状态在符合流程时更新，经纪人由房产决定。"))
            # 直接通过 ORM 指定开始时间时，也用同一个开始时间计算默认结束。
            normalized = dict(values, state="scheduled")
            start = fields.Datetime.to_datetime(normalized.get("start_at", defaults.get("start_at")))
            if start and "end_at" not in normalized:
                normalized["end_at"] = start + timedelta(hours=1)
            prepared.append(normalized)  # 用正常 ORM 批量写入该记录。

        property_ids = [values.get("property_id", defaults.get("property_id")) for values in prepared]  # 汇总本批预约都将归属哪些房产。
        properties = self.env["estate.property"].browse([property_id for property_id in property_ids if property_id])  # 建立所有非空房产的 ORM 记录集。
        # 与成交同步，以免在房产成交的同一时刻插入新预约。
        properties._lock_workflow()
        if any(property_record.state != "listed" for property_record in properties):  # 禁止为未挂牌或已结束的房产新建预约。
            raise UserError(_("只有挂牌房产可以新建看房预约。"))
        return super().create(prepared)  # 让 ORM 统一执行入库、约束和字段重算。

    def _lock_and_read_state(self, operation="write"):
        # 子记录与房产继承同一访问范围，并共享房产上的事务锁。
        self.check_access(operation)  # 按调用方传入的读写操作检查权限。
        self.property_id._lock_workflow()  # 通过 Many2one 关系取得这些房产并锁定。
        self.invalidate_recordset(["state"])  # 锁定后重新从数据库读取预约状态。
        self.check_access(operation)  # 按调用方传入的读写操作检查权限。

    def write(self, values):
        self._lock_and_read_state()  # 串行化该房产上的预约变动并核对权限。
        if {"state", "property_id", "agent_id"}.intersection(values):  # 防止导入或 RPC 直接绕过状态与归属控制。
            raise UserError(_("请使用预约按钮变更状态。房产和经纪人由原预约决定。"))
        if any(visit.state != "scheduled" for visit in self):  # 终态预约只能作为历史记录查看。
            raise UserError(_("只能修改已预约的记录。"))
        return super().write(values)  # 交给 ORM 保存普通字段并重查时间约束。

    @api.ondelete(at_uninstall=False)  # 卸载模块时跳过这项业务删除限制。
    def _unlink_scheduled_visits(self):
        # 已完成和已取消的访问用于保留历史。
        self._lock_and_read_state("unlink")  # 验证删除权限并锁定原房产。
        if any(visit.state != "scheduled" for visit in self):  # 终态预约只能作为历史记录查看。
            raise UserError(_("只能删除已预约的记录。"))

    def _transition_from_scheduled(self, new_state):
        self._lock_and_read_state()  # 串行化该房产上的预约变动并核对权限。
        if any(visit.state != "scheduled" for visit in self):  # 终态预约只能作为历史记录查看。
            raise UserError(_("只有已预约记录可以完成或取消。"))
        return super().write({"state": new_state})  # 只在流程校验通过后写入目标状态。

    def action_mark_done(self):
        # 完成预约可由负责该房产的经纪人或经理操作。
        return self._transition_from_scheduled("done")  # 将预约置为已完成并保留记录。

    def action_cancel(self):
        # 取消结果保留在同一条预约记录。
        return self._transition_from_scheduled("cancelled")  # 保存取消结果，以便查看历史。
