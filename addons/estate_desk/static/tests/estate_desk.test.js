// HOOT 使用浏览器中的 Odoo 模块加载器执行前端断言。
import { expect, test } from "@odoo/hoot";
// 测试调用工作台自己构建查询与跳转的函数。
import { makeEstateQueueAction, makeEstateQueues } from "@estate_desk/estate_desk";

test("带看队列在同一 UTC 秒分界，三个队列都限定当前账号", () => {
    // 固定输入确保测试不受浏览器时间、时区或数据库 ID 影响。
    const userId = 13;
    const cutoff = "2026-12-03 13:00:00";
    const [upcoming, overdue, offers] = makeEstateQueues(userId, cutoff);

    // 截止时刻只进入待带看。此前开始且仍未完成的预约进入逾期。
    expect(upcoming.domain).toEqual([
        ["agent_id", "=", userId],
        ["state", "=", "scheduled"],
        ["start_at", ">=", cutoff],
    ]);
    expect(overdue.domain).toEqual([
        ["agent_id", "=", userId],
        ["state", "=", "scheduled"],
        ["start_at", "<", cutoff],
    ]);
    // 只有当前账号已提交的报价进入确认队列。
    expect(offers.domain).toEqual([
        ["agent_id", "=", userId],
        ["state", "=", "submitted"],
    ]);
});

test("主管队列交给服务器按团队访问规则过滤", () => {
    // 主管使用相同的状态和时间定义，ORM 查询域不限制为主管自己负责的记录。
    const cutoff = "2026-12-03 13:00:00";
    const [upcoming, overdue, offers] = makeEstateQueues(13, cutoff, true);
    expect(upcoming.domain).toEqual([["state", "=", "scheduled"], ["start_at", ">=", cutoff]]);
    expect(overdue.domain).toEqual([["state", "=", "scheduled"], ["start_at", "<", cutoff]]);
    expect(offers.domain).toEqual([["state", "=", "submitted"]]);
});

test("点击队列使用计数快照里的 domain，后续时间不会挪动边界", () => {
    // 模拟两个刷新轮次，旧卡片的筛选必须仍然针对各自批次。
    const first = makeEstateQueues(22, "2026-12-03 13:00:00");
    const second = makeEstateQueues(22, "2026-12-03 13:05:00");
    for (const [index, queue] of first.entries()) {
        const action = makeEstateQueueAction(queue);
        // 校验原生列表的模型、条件和视图定义。
        expect(action.res_model).toBe(queue.model);
        expect(action.domain).toBe(queue.domain);
        expect(action.views).toEqual([[false, "list"], [false, "form"]]);
        if (index < 2) {
            expect(action.domain).not.toEqual(second[index].domain);
        }
    }
});
