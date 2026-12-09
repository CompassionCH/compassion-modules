# Existing events get their UTM, as new ones do (_ensure_utm): a source, or a
# campaign for the peer-to-peer fundraising events (crowdfunding, sport). All
# events, past ones included: their sponsorships and invoices then have the
# event as source in the fundraising reports. Their origins, their accounts
# (Track expenses reuses the event's account) and the sponsorships of their
# origins that have none take them.
from openupgradelib import openupgrade

from odoo import SUPERUSER_ID, api

BATCH = 500


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    events = env["crm.event.compassion"].with_context(active_test=False).search([])
    for i in range(0, len(events), BATCH):
        batch = events[i : i + BATCH]
        batch.with_context(no_sync=True)._ensure_utm()
        env.flush_all()
        env.invalidate_all()
    openupgrade.logged_query(
        cr,
        """
        UPDATE recurring_contract_origin o
        SET campaign_id = coalesce(o.campaign_id, e.campaign_id),
            source_id = coalesce(o.source_id, e.source_id)
        FROM crm_event_compassion e
        WHERE e.id = o.event_id
            AND (o.campaign_id IS NULL AND e.campaign_id IS NOT NULL
                 OR o.source_id IS NULL AND e.source_id IS NOT NULL)
        """,
    )
    openupgrade.logged_query(
        cr,
        """
        UPDATE account_analytic_account a
        SET source_id = coalesce(a.source_id, e.source_id),
            campaign_id = coalesce(
                a.campaign_id,
                CASE WHEN e.type IN ('crowdfunding', 'sport') THEN e.campaign_id END
            )
        FROM crm_event_compassion e
        WHERE e.analytic_id = a.id
            AND (a.source_id IS NULL AND e.source_id IS NOT NULL
                 OR a.campaign_id IS NULL AND e.campaign_id IS NOT NULL
                    AND e.type IN ('crowdfunding', 'sport'))
        """,
    )
    openupgrade.logged_query(
        cr,
        """
        UPDATE recurring_contract c
        SET campaign_id = o.campaign_id
        FROM recurring_contract_origin o
        WHERE o.id = c.origin_id
            AND o.campaign_id IS NOT NULL
            AND c.campaign_id IS NULL
        """,
    )
    # Sponsorships without source, or with the Unknown one, follow their origin
    unknown = env.ref("sponsorship_compassion.utm_source_unknown", False)
    openupgrade.logged_query(
        cr,
        """
        UPDATE recurring_contract c
        SET source_id = o.source_id
        FROM recurring_contract_origin o
        WHERE o.id = c.origin_id
            AND o.source_id IS NOT NULL
            AND (c.source_id IS NULL OR c.source_id = %s)
        """,
        (unknown.id if unknown else None,),
    )
