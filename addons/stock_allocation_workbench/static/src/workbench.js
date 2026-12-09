/** @odoo-module **/

import { Component, onMounted, useState } from "@odoo/owl";
import { deserializeDateTime, formatDateTime } from "@web/core/l10n/dates";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const BATCH_MODEL = "allocation.batch";
const BATCH_FIELDS = ["name", "sku", "warehouse", "available_qty", "state", "revision"];
const numberFormat = new Intl.NumberFormat();

const STRATEGIES = {
    fifo: { label: _t("First ordered, first served"), rule: _t("Rank by order time, then by record ID.") },
    due: { label: _t("Earliest delivery first"), rule: _t("Rank by promised delivery date. For orders due the same day, use business priority, order time, and record ID.") },
    complete: {
        label: _t("Most complete orders"),
        rule: _t("Fill as many whole orders as possible. Prefer earlier delivery when the maximum is unchanged, then allocate the remaining stock by due date."),
    },
};

const PLAN_STATES = {
    submitted: _t("Awaiting Approval"),
    approved: _t("Approved"),
    superseded: _t("Superseded"),
};

function formatQty(value) {
    return numberFormat.format(value);
}

// 服务端的业务校验消息可直接给用户定位原因，技术异常使用简短的重试提示。
function failureMessage(error, fallback) {
    if (["odoo.exceptions.AccessError", "odoo.exceptions.UserError", "odoo.exceptions.ValidationError"].includes(error?.data?.name)) {
        return error.data.message || fallback;
    }
    return fallback;
}

function operationId() {
    // getRandomValues also works on local development servers without TLS.
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

class AllocationComparison extends Component {
    static template = "stock_allocation_workbench.AllocationComparison";
    static props = { rows: Array, strategyCodes: Array, strategy: String, changedOnly: Boolean, onOpenOrder: Function };

    setup() {
        this.state = useState({ expandedRow: null });
        this.formatQty = formatQty;
        this.strategies = STRATEGIES;
    }

    get visibleRows() {
        // 保留服务端原始行。这里只决定显示范围和阅读顺序。
        const rank = this.props.strategy + "_rank";
        return this.props.rows
            .filter((row) => !this.props.changedOnly || this.rowDelta(row) !== 0)
            .sort((left, right) => left[rank] - right[rank]);
    }

    toggleRow(id) {
        this.state.expandedRow = this.state.expandedRow === id ? null : id;
    }

    get comparisonStrategy() {
        // 当用户选了基线，仍提供相对于基线的交期变化。
        return this.props.strategy === "fifo" ? "due" : this.props.strategy;
    }

    rowDelta(row) {
        return row[this.comparisonStrategy] - row.fifo;
    }

    formatDelta(delta) {
        if (delta === 0) {
            return "0";
        }
        return (delta < 0 ? "−" : "+") + formatQty(Math.abs(delta));
    }

    rowShortage(row, strategy) {
        return row.quantity - row[strategy];
    }
}

export class AllocationWorkbench extends Component {
    static template = "stock_allocation_workbench.Workbench";
    static components = { AllocationComparison };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.formatQty = formatQty;
        this.strategies = STRATEGIES;
        this.planStates = PLAN_STATES;
        this.state = useState({
            batches: [], batchId: Number(this.props.action?.params?.batchId) || null, snapshot: null,
            loadingBatches: true, loadingPreview: false, writing: false,
            batchError: "", previewError: "", writeError: "", notice: "", requiresRefresh: false,
            strategy: "due", changedOnly: false, reason: "",
            pendingOperation: null, supplyQty: "", supplyQuote: null, supplyError: "", quotingSupply: false,
        });
        onMounted(() => { void this.loadBatches(); });
    }

    get busy() {
        return this.state.loadingBatches || this.state.loadingPreview || this.state.writing;
    }

    get strategyCodes() {
        return this.state.snapshot?.strategy_codes ?? ["fifo", "due"];
    }

    get comparisonStrategy() {
        return this.state.strategy === "fifo" ? "due" : this.state.strategy;
    }

    get changedCount() {
        const strategy = this.comparisonStrategy;
        return this.state.snapshot?.rows.filter((row) => row[strategy] !== row.fifo).length ?? 0;
    }

    get capacityShare() {
        const { totals } = this.state.snapshot;
        return totals.demand ? 100 * totals.allocated / totals.demand : 0;
    }

    get biggestLoss() {
        if (this.state.strategy === "fifo") {
            return null;
        }
        return this.state.snapshot.rows.reduce((loss, row) => {
            return row[this.state.strategy] - row.fifo < (loss ? loss[this.state.strategy] - loss.fifo : 0) ? row : loss;
        }, null);
    }

    formatPlanTime(timestamp) {
        // ORM 返回 UTC，交给 Odoo 按当前账号的时区和日期格式显示。
        return timestamp ? formatDateTime(deserializeDateTime(timestamp), { showSeconds: false }) : "";
    }

    async loadBatches() {
        this.state.loadingBatches = true;
        this.state.batchError = "";
        try {
            // 搜索沿用当前会话的模型 ACL 和批次记录规则。
            this.state.batches = await this.orm.searchRead(BATCH_MODEL, [], BATCH_FIELDS, { order: "id asc" });
            const selected = this.state.batches.find((batch) => batch.id === this.state.batchId);
            this.state.batchId = (selected ?? this.state.batches[0])?.id ?? null;
        } catch (error) {
            this.state.batchError = failureMessage(error, _t("Unable to load accessible batches. Retry."));
        } finally {
            this.state.loadingBatches = false;
        }
        if (this.state.batchId && !this.state.batchError) {
            await this.refresh();
        }
    }

    async selectBatch(event) {
        if (this.busy || this.state.pendingOperation) {
            return;
        }
        const id = Number(event.currentTarget.value);
        if (!id || id === this.state.batchId) {
            return;
        }
        this.state.batchId = id;
        // 切换批次清空旧批次的试算和表单，避免按上一个批次的结果提交。
        this.state.snapshot = null;
        this.state.strategy = "due";
        this.state.reason = "";
        this.state.changedOnly = false;
        this.state.notice = "";
        this.state.writeError = "";
        await this.refresh();
    }

    setStrategy(strategy) {
        this.state.strategy = strategy;
    }

    async refresh() {
        if (!this.state.batchId || this.state.loadingPreview || this.state.writing) {
            return;
        }
        this.state.loadingPreview = true;
        this.state.previewError = "";
        this.state.writeError = "";
        try {
            // 三种分配方案和输入版本由服务端在同一轮计算。
            const snapshot = await this.orm.call(BATCH_MODEL, "get_workbench", [[this.state.batchId]]);
            const approved = snapshot.plans.find((plan) => plan.state === "approved");
            if (snapshot.batch.state === "approved" && approved && STRATEGIES[approved.strategy]) {
                // 已批准的批次默认高亮实际获批策略，包括获批为先下单先分的情况。
                this.state.strategy = approved.strategy;
            }
            if (!(snapshot.strategy_codes ?? ["fifo", "due"]).includes(this.state.strategy)) {
                // 升级前已审批记录只有两个历史策略。
                this.state.strategy = "due";
            }
            this.state.snapshot = snapshot;
            this.state.requiresRefresh = Boolean(this.state.pendingOperation);
            this.state.supplyQty = String(snapshot.batch.available_qty);
            this.state.supplyQuote = null;
            this.state.supplyError = "";
        } catch (error) {
            this.state.previewError = failureMessage(error, _t("Unable to load orders and the allocation preview. Recalculate."));
            this.state.requiresRefresh = true;
        } finally {
            this.state.loadingPreview = false;
        }
    }

    async submitPlan() {
        const { snapshot, strategy } = this.state;
        const reason = this.state.reason.trim();
        if (this.busy || this.state.requiresRefresh || snapshot?.batch.state !== "open" || !snapshot.rows.length || !reason) {
            return;
        }
        // 后台重算并保存快照。输入和算法都按预览版本校验。
        await this.applyPlanChange(
            "action_submit_plan", [strategy, snapshot.batch.revision, reason, snapshot.algorithm_version], _t("Plan submitted for approval.")
        );
    }

    canApprove(plan) {
        const batch = this.state.snapshot.batch;
        return batch.can_approve && batch.state === "open" && plan.state === "submitted"
            && plan.revision === batch.revision;
    }

    async approvePlan(plan) {
        if (this.busy || this.state.requiresRefresh || !this.canApprove(plan)) {
            return;
        }
        await this.applyPlanChange("action_approve_plan", [plan.id], _t("Plan approved and recorded in the plan history."));
    }

    async applyPlanChange(method, params, success) {
        return this.sendOperation({ method, params, success, batchId: this.state.batchId, key: operationId() });
    }

    async retryOperation() {
        if (!this.busy && this.state.pendingOperation) {
            await this.sendOperation(this.state.pendingOperation);
        }
    }

    async sendOperation(operation) {
        this.state.writing = true;
        this.state.notice = "";
        this.state.writeError = "";
        try {
            const { batchId, method, params, key, success } = operation;
            await this.orm.call(BATCH_MODEL, method, [[batchId], ...params, key]);
            this.state.pendingOperation = null;
            this.state.notice = success;
            this.state.reason = "";
        } catch (error) {
            // A transport failure can follow a commit. Resend exactly the same operation and key.
            const rejected = ["odoo.exceptions.AccessError", "odoo.exceptions.UserError", "odoo.exceptions.ValidationError"]
                .includes(error?.data?.name);
            this.state.pendingOperation = rejected ? null : operation;
            this.state.writeError = failureMessage(error, _t("The server response was lost. Retry the same operation to recover its result."));
            this.state.requiresRefresh = true;
        } finally {
            this.state.writing = false;
        }
        if (!this.state.writeError) {
            await this.refresh();
        }
    }

    async quoteSupply() {
        const { snapshot, supplyQty } = this.state;
        const quantity = Number(supplyQty);
        if (this.state.quotingSupply || !snapshot) {
            return;
        }
        this.state.supplyQuote = null;
        if (!supplyQty.trim() || !Number.isInteger(quantity) || quantity < 0 || quantity > 2147483647) {
            this.state.supplyError = _t("Enter a whole number between 0 and 2,147,483,647.");
            return;
        }
        this.state.quotingSupply = true;
        this.state.supplyError = "";
        try {
            const quote = await this.orm.call(
                BATCH_MODEL, "quote_supply", [[snapshot.batch.id], quantity, snapshot.batch.revision, snapshot.algorithm_version]
            );
            if (this.state.snapshot === snapshot) {
                this.state.supplyQuote = quote;
            }
        } catch (error) {
            this.state.supplyError = failureMessage(error, _t("Could not calculate the supply scenario. Refresh the batch and retry."));
        } finally {
            this.state.quotingSupply = false;
        }
    }

    openOrder(id) {
        return this.openRecord("allocation.demand", id, _t("Order Demand"));
    }

    openPlan(id) {
        return this.openRecord("allocation.plan", id, _t("Plan Snapshot"));
    }

    openRecord(model, id, name) {
        // 由 Odoo 解析模型的默认表单与记录权限，JS 不绑定数据库中的视图编号。
        return this.action.doAction({
            type: "ir.actions.act_window", name, res_model: model,
            res_id: id, views: [[false, "form"]], target: "current",
        });
    }
}

registry.category("actions").add("stock_allocation_workbench.Workbench", AllocationWorkbench);
