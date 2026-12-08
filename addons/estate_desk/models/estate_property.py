# _t 对应的服务端翻译函数是 _。models 提供 Odoo 模型继承。
from odoo import _, models
from odoo.exceptions import AccessError  # 在权限不满足时给 Web 客户端一个可理解的错误。


class EstateProperty(models.Model):
    # 仅声明 _inherit 就会扩展业务 addon 已登记的模型。
    _inherit = "estate.property"

    def action_open_estate_desk(self):
        # 当前按钮来自一条房源，记录 ID 仍需按当前会话权限检查。
        self.ensure_one()
        self.check_access("read")
        # 界面 groups 控制按钮显示。方法也确认调用者属于经纪或继承其权限的主管。
        if not self.env.user.has_group("estate_practice.group_estate_agent"):
            raise AccessError(_("此工作台仅对房产经纪人和主管开放。"))
        # 按 XML ID 取回已登记的客户端动作描述，底层记录数字不依赖数据库。
        return self.env["ir.actions.actions"]._for_xml_id("estate_desk.estate_desk_action")
