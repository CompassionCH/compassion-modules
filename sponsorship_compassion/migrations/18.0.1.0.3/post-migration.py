import logging

from openupgradelib import openupgrade

_logger = logging.getLogger(__name__)


def _recount_won_sponsorships(env):
    """Recount the won sponsorships of every origin: the stored values of
    origins whose last sponsorship was moved or deleted can be stale."""
    origins = env["recurring.contract.origin"].search([])
    origins._compute_won_sponsorships()
    origins.flush_recordset(["won_sponsorships", "conversion_rate"])
    return origins


@openupgrade.migrate()
def migrate(env, version):
    origins = _recount_won_sponsorships(env)
    _logger.info("T3713: recounted won sponsorships of %s origins", len(origins))
