import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Recompute the stored income of the events that have donations booked
    directly from a bank statement line."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    event_obj = env["crm.event.compassion"].with_context(active_test=False)
    lines = env["account.move.line"].search(event_obj.search([])._bank_income_domain())
    events = lines.event_id
    before = sum(events.mapped("total_income"))
    env.add_to_compute(events._fields["total_income"], events)
    events.modified(["total_income"])
    env.flush_all()
    _logger.info(
        "total_income recomputed for %s events, net difference %.2f",
        len(events),
        sum(events.mapped("total_income")) - before,
    )
