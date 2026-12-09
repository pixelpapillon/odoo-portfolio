"""关闭旧版并发审批遗留的报价，保留已成交依据。"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    # 只修复成交依据完整可核对的记录。原报价不删除，历史金额和负责人保持原值。
    cr.execute("""
        UPDATE estate_property_offer AS pending
           SET state = 'rejected'
          FROM estate_property AS property
          JOIN estate_property_offer AS selected
            ON selected.id = property.accepted_offer_id
           AND selected.property_id = property.id
           AND selected.state = 'accepted'
         WHERE property.state IN ('offer_accepted', 'sold')
           AND selected.price = property.selling_price
           AND selected.price > 0
           AND selected.price < 'Infinity'::double precision
           AND pending.property_id = property.id
           AND pending.id <> selected.id
           AND pending.state IN ('draft', 'submitted')
     RETURNING pending.id
    """)
    repaired_ids = [row[0] for row in cr.fetchall()]
    if repaired_ids:
        env = api.Environment(cr, SUPERUSER_ID, {})
        repaired = env["estate.property.offer"].browse(repaired_ids)
        # SQL 更新后告知 ORM 重新计算房产上的最高有效报价。
        repaired.invalidate_recordset(["state"], flush=False)
        repaired.modified(["state"])
        env.flush_all()
    _logger.info("Reconciled %d competing estate offers after upgrading %s", len(repaired_ids), version)
