from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """为原单公司数据确定统一归属，保留已经写过的历史快照。"""
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("ALTER TABLE allocation_batch ADD COLUMN IF NOT EXISTS company_id integer")
    cr.execute("UPDATE allocation_batch SET company_id = %s WHERE company_id IS NULL", (env.company.id,))
