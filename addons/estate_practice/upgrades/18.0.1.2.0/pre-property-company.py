"""Backfill property ownership before Odoo makes company_id required."""

import logging

from odoo.tools.sql import column_exists

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("ALTER TABLE estate_property ADD COLUMN IF NOT EXISTS company_id integer")
    assigned_agent = column_exists(cr, "estate_property", "agent_id")
    if assigned_agent:
        # Existing owner assignment is the only available historical ownership signal.
        cr.execute("""
            UPDATE estate_property AS property
               SET company_id = agent.company_id
              FROM res_users AS agent
             WHERE property.company_id IS NULL AND property.agent_id = agent.id
        """)
    by_agent = cr.rowcount if assigned_agent else 0
    cr.execute("""
        UPDATE estate_property AS property
           SET company_id = main_company.res_id
          FROM ir_model_data AS main_company
         WHERE property.company_id IS NULL
           AND main_company.module = 'base' AND main_company.name = 'main_company'
           AND main_company.model = 'res.company'
    """)
    _logger.info("Backfilled %d estate companies from agents, %d from the main company", by_agent, cr.rowcount)
    cr.execute("SELECT count(*) FROM estate_property WHERE company_id IS NULL")
    if cr.fetchone()[0]:
        raise RuntimeError("Estate company backfill could not resolve every property's owner company.")
