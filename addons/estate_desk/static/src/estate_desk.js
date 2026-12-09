/** @odoo-module **/

// Owl 负责组件和响应式状态。挂载后发请求，先让初始加载提示出现在页面上。
import { Component, onMounted, useEffect, useRef, useState } from "@odoo/owl";
// 日期助手负责服务器的 UTC 字符串与 Odoo 用户语言、时区之间的转换。
import { deserializeDateTime, formatDateTime } from "@web/core/l10n/dates";
// 同一批文字可进入 Odoo 翻译流程。
import { _t } from "@web/core/l10n/translation";
// Web 客户端从 actions 注册表通过 tag 寻找组件。
import { registry } from "@web/core/registry";
// ORM 服务传递会话上下文，action 服务打开 Odoo 原生视图。
import { useService } from "@web/core/utils/hooks";

const VISIT_MODEL = "estate.property.visit";
const QUEUE_LABELS = {
    upcoming: { label: _t("Upcoming visits"), detail: _t("The scheduled visit has not started") },
    ongoing: { label: _t("Visits in progress"), detail: _t("Within the scheduled visit time") },
    overdue: { label: _t("Overdue visits"), detail: _t("Scheduled visit time ended without an update") },
    offer: { label: _t("Offers awaiting approval"), detail: _t("Submitted and awaiting manager approval") },
};

// 用对象描述动作，安装到任何数据库后都由模型解析原生视图。
export function makeEstateQueueAction(queue) {
    return {
        type: "ir.actions.act_window", // 挂载后回到熟悉的 Odoo 原生视图。
        name: queue.label, // 面包屑继续使用相同的队列名。
        res_model: queue.model, // 当前三张卡可使用两个不同模型。
        views: [[false, "list"], [false, "form"]], // 默认列表可进入每条记录的表单。
        domain: queue.domain, // 直接引用统计所用的数组，点击时不重新取时间。
        target: "current", // 沿同一工作台的导航历史进入子清单。
    };
}

// 子组件只接收展示数据和点击回调，ORM 查询仍在工作台统一完成。
class EstateQueueCard extends Component {
    static template = "estate_desk.EstateQueueCard"; // 对应本模块中的卡片 XML 模板。
    static props = { queue: Object, onOpen: Function, slots: { type: Object, optional: true } }; // 条件说明可通过 slot 定制。
}

// 客户端动作层负责组织数据、处理异步结果并发起导航。
export class EstateDesk extends Component {
    static template = "estate_desk.EstateDesk"; // 与模板名保持一致，和动作 tag 可以共用名称。
    static components = { EstateQueueCard }; // XML 以子组件名复用三张队列卡。
    static props = ["*"]; // 允许 Odoo 动作容器提供的 action、className 等属性。

    setup() {
        this.orm = useService("orm"); // 搜索与计数在当前账号的模型环境中运行。
        this.action = useService("action"); // 交给 Odoo 管理面包屑、原生视图和返回操作。
        this.state = useState({ snapshot: null, loading: false, failed: false }); // 区分首次加载、已有数据和失败。
        this.retryButton = useRef("retryButton"); // 对应错误区域挂载后的重试按钮。
        useEffect((failed) => { // 错误区域渲染后，给键盘操作一个直接入口。
            if (failed) {
                this.retryButton.el?.focus(); // 元素尚未挂载或已经移除时安全跳过。
            }
        }, () => [this.state.failed]); // 只在失败状态切换时触发，不干扰普通刷新。
        onMounted(() => { // 首次画出模板后再请求，让页面可显示初始加载状态。
            void this.refresh(); // refresh 自己收敛请求失败，挂载钩子可立即返回。
        });
    }

    async refresh() {
        if (this.state.loading) { // 合并重复点击，防止旧响应覆盖新结果。
            return;
        }
        this.state.loading = true; // OWL 更新按钮和加载反馈。
        this.state.failed = false; // 一轮重试开始后收起上轮的失败提示。
        try { // 角色查询、计数、预览都成功后才更新快照。
            // 角色、计数、预览和列表条件均出自同一个服务器事务。
            const snapshot = await this.orm.call("estate.property", "get_estate_desk_snapshot", []);
            this.state.snapshot = {
                teamScope: snapshot.team_scope,
                updatedAt: formatDateTime(deserializeDateTime(snapshot.captured_at), { showSeconds: false }),
                queues: snapshot.queues.map((queue) => ({ ...queue, ...QUEUE_LABELS[queue.key] })),
                visits: snapshot.visits.map((visit) => {
                    const start = deserializeDateTime(visit.start_at); // 用 Odoo 日期助手读服务器 UTC 时间。
                    return {
                        id: visit.id, // 原生表单定位一条可读记录。
                        name: visit.name, // 使预约可识别，房源名跟随显示。
                        propertyName: visit.property_id?.[1] || "", // Many2one 搜索结果由 ID 和显示名组成。
                        displayStart: formatDateTime(start, { showSeconds: false }), // 以用户时区展示日期和时间。
                        isoStart: start.toISO(), // 给 <time> 提供含时区、机器可读的时间。
                    };
                }),
            };
        } catch { // 网络或数据读取失败共用回退状态。
            // 保留上一轮完整快照。用户可读旧数据，也能主动再试。
            this.state.failed = true;
        } finally { // 每轮请求都负责复位控制按钮。
            // 成功或失败都解锁刷新操作。
            this.state.loading = false;
        }
    }

    openQueue(queue) {
        return this.action.doAction(makeEstateQueueAction(queue)); // 用卡片自己的查询条件进入清单。
    }

    openVisit(visitId) {
        return this.action.doAction({
            type: "ir.actions.act_window", // 预约详情继续使用业务模块的原生表单。
            name: _t("Visit details"), // 在面包屑提示当前已经进入记录详情。
            res_model: VISIT_MODEL, // 由模型决定默认 form 视图。
            res_id: visitId, // 这是一条实际的搜索结果 ID。
            views: [[false, "form"]], // 点预览行可一步进入单条预约。
            target: "current", // 使用工作台的原生导航栈。
        });
    }
}

// 服务器动作的 tag 与此键一致时，Web 客户端挂载 EstateDesk。
registry.category("actions").add("estate_desk.EstateDesk", EstateDesk);
