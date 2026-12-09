import { click, expect, test } from "@odoo/hoot";
import { animationFrame, Deferred } from "@odoo/hoot-mock";
import { mockService, mountWithCleanup } from "@web/../tests/web_test_helpers";
import { EstateDesk, makeEstateQueueAction } from "@estate_desk/estate_desk";

function makeSnapshot({ teamScope = false, count = 3 } = {}) {
    // 固定服务器返回的时间和筛选，前端测试无需重新实现后端业务。
    const queues = [{
        key: "upcoming",
        model: "estate.property.visit",
        domain: [["state", "=", "scheduled"], ["start_at", ">", "2030-01-02 09:00:00"]],
        count,
    }];
    return {
        captured_at: "2030-01-02 09:00:00",
        team_scope: teamScope,
        queues,
        visits: [],
    };
}

test("清单动作直接复用服务器提供的域", () => {
    const queue = { ...makeSnapshot().queues[0], label: "Upcoming visits" };
    const action = makeEstateQueueAction(queue);
    expect(action.res_model).toBe(queue.model);
    expect(action.domain).toBe(queue.domain);
    expect(action.views).toEqual([[false, "list"], [false, "form"]]);
});

test("单一快照显示个人范围，队列点击沿用后端域", async () => {
    const snapshot = makeSnapshot();
    mockService("orm", {
        async call(model, method, args) {
            expect.step([model, method, args]);
            return snapshot;
        },
    });
    mockService("action", {
        async doAction(action) {
            expect(action.domain).toEqual(snapshot.queues[0].domain);
            expect(String(action.name)).toBe("Upcoming visits");
            expect.step("open");
        },
    });
    await mountWithCleanup(EstateDesk);
    await animationFrame();
    expect(".o_estate_desk_subtitle").toHaveText("My visits and offers");
    expect("[data-queue=upcoming] .o_estate_desk_queue_count").toHaveText("3");
    await click("[data-queue=upcoming]");
    expect.verifySteps([["estate.property", "get_estate_desk_snapshot", []], "open"]);
});

test("刷新合并重复请求，失败保留快照，重试显示新团队数据", async () => {
    const pending = new Deferred();
    let count = 0;
    mockService("orm", {
        async call(model, method, args) {
            expect.step([model, method, args]);
            count++;
            if (count === 2) {
                return pending;
            }
            return makeSnapshot({ teamScope: count === 3, count: count === 3 ? 5 : 3 });
        },
    });
    const desk = await mountWithCleanup(EstateDesk);
    await animationFrame();
    expect("[data-queue=upcoming] .o_estate_desk_queue_count").toHaveText("3");
    const refresh = desk.refresh();
    await desk.refresh();
    await animationFrame();
    expect(".o_estate_desk_refresh:disabled").toHaveCount(1);
    expect("[data-queue=upcoming] .o_estate_desk_queue_count").toHaveText("3");
    pending.reject(new Error("connection lost"));
    await refresh;
    await animationFrame();
    expect(".o_estate_desk_error").toHaveText(/Showing the last successful update/);
    expect(".o_estate_desk_error button").toBeFocused();
    expect("[data-queue=upcoming] .o_estate_desk_queue_count").toHaveText("3");
    await click(".o_estate_desk_error button");
    await animationFrame();
    expect(".o_estate_desk_error").toHaveCount(0);
    expect(".o_estate_desk_subtitle").toHaveText("Team visits and offers");
    expect("[data-queue=upcoming] .o_estate_desk_queue_count").toHaveText("5");
    expect.verifySteps(Array.from({ length: 3 }, () => ["estate.property", "get_estate_desk_snapshot", []]));
});
