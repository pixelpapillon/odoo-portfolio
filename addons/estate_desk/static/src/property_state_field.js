/** @odoo-module **/

// 字段组件也是 Owl 组件，标准 props 提供视图加载的 record 与字段名。
import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry"; // 字段部件与客户端动作使用同一种注册表机制。
import { standardFieldProps } from "@web/views/fields/standard_field_props";

// 样式反映进度。文字仍从 selection 元数据读取，颜色不承担唯一的状态区分。
const STATE_TONE = {
    draft: "neutral", // 刚登记的草稿房源保留普通样式。
    listed: "pending", // 挂牌但尚未接受报价的房源处于进行中。
    offer_accepted: "progress", // 已接受时进度已改变。
    sold: "closed", // 成交以完成状态显示。
    cancelled: "closed", // 关闭的房源仍按 selection 原文标明原因。
};

// 只读的列表展示示范一个字段 widget 如何消费同一行的模型数据。
export class EstatePropertyStateField extends Component {
    static template = "estate_desk.EstatePropertyStateField"; // XML 模板跟随 JS 作为 backend assets 加载。
    static props = standardFieldProps; // 兼容 Odoo 标准字段挂载语义。

    get value() {
        return this.props.record.data[this.props.name]; // 从当前行读取当前字段的技术值。
    }

    get label() {
        const selection = this.props.record.fields[this.props.name].selection; // 读取 Odoo 提供的可翻译选项。
        return selection.find(([value]) => value === this.value)?.[1] || ""; // 阻止技术值泄露为界面标签。
    }

    get tone() {
        return STATE_TONE[this.value] || "neutral"; // 新增状态也有稳定、可读的默认样式。
    }
}

// 视图里将 widget 写成下列名称，就会用此组件渲染 Selection 字段。
registry.category("fields").add("estate_desk_property_state", {
    component: EstatePropertyStateField, // 选择当前组件实现字段展示。
    supportedTypes: ["selection"], // 限制注册项用于具有选项元数据的字段。
});
