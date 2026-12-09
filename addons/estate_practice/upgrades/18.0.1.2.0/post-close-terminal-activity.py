"""Reconcile active visits and offers on legacy terminal properties."""

import logging

from odoo import SUPERUSER_ID, api
from odoo.tools import SQL

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    # Child ownership is always derived from the property; keep any healthy row unchanged.
    for table_name in ("estate_property_visit", "estate_property_offer"):
        cr.execute(SQL("""
            UPDATE %s AS activity
               SET company_id = property.company_id
              FROM estate_property AS property
             WHERE property.id = activity.property_id
               AND activity.company_id IS DISTINCT FROM property.company_id
        """, SQL.identifier(table_name)))
    cr.execute("""
        UPDATE estate_property_visit AS visit
           SET state = 'cancelled'
          FROM estate_property AS property
         WHERE visit.property_id = property.id
           AND visit.state = 'scheduled'
           AND property.state IN ('sold', 'cancelled')
    """)
    closed_visits = cr.rowcount
    cr.execute("""
        UPDATE estate_property_offer AS pending
           SET state = 'rejected'
          FROM estate_property AS property
          LEFT JOIN estate_property_offer AS selected
             ON selected.id = property.accepted_offer_id
            AND selected.property_id = property.id
            AND selected.state = 'accepted'
         WHERE pending.property_id = property.id AND pending.state IN ('draft', 'submitted')
           AND (property.state = 'cancelled' OR (
                property.state IN ('sold', 'offer_accepted')
                AND selected.price = property.selling_price
                AND selected.price > 0 AND selected.price < 'Infinity'::double precision
           ))
     RETURNING pending.id
    """)
    repaired_ids = [row[0] for row in cr.fetchall()]
    if repaired_ids:
        env = api.Environment(cr, SUPERUSER_ID, {})
        offers = env["estate.property.offer"].browse(repaired_ids)
        offers.invalidate_recordset(["state"], flush=False)
        offers.modified(["state"])
        env.flush_all()
    _logger.info("Closed %d historical visits and reconciled %d historical offers", closed_visits, len(repaired_ids))
