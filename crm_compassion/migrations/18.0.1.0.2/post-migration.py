import logging

from openupgradelib import openupgrade

_logger = logging.getLogger(__name__)


def _refresh_won_sponsorships(env):
    """The won sponsorships of events are stored copies of their origin's
    values. Recount the origins here, with this module loaded, so that the
    copies on the events are refreshed as well."""
    events = env["crm.event.compassion"].with_context(active_test=False).search([])
    events.origin_id._compute_won_sponsorships()
    for fname in ("won_sponsorships", "conversion_rate"):
        env.add_to_compute(events._fields[fname], events)
    events.flush_recordset(["won_sponsorships", "conversion_rate"])
    return events


@openupgrade.migrate()
def migrate(env, version):
    events = _refresh_won_sponsorships(env)
    _logger.info("T3713: updated won sponsorships of %s events", len(events))
