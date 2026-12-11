from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Register the GMC terms used by children and projects. Terms
    already translated in all languages are marked as reviewed, the others
    wait for review. The daily summary only sends the terms received later.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["compassion.gmc.term"]._sync_all_terms(initial=True)
    env["compassion.gmc.term"]._mark_all_terms_as_sent()
