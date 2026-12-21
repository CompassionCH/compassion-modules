##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from datetime import datetime, timedelta

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEventFromLead(TransactionCase):
    """An event created from an opportunity gets its own origin, even when an
    origin already carries the name of the opportunity (T3790)."""

    def test_create_event_from_lead(self):
        partner = self.env["res.partner"].create({"name": "Lead church"})
        lead = self.env["crm.lead"].create(
            {"name": "Lead church", "partner_id": partner.id}
        )
        self.env["recurring.contract.origin"].create(
            {"type": "partner", "partner_id": partner.id}
        )
        context = lead.create_event()["context"]
        start = datetime(2027, 10, 31, 10)
        event = (
            self.env["crm.event.compassion"]
            .with_context(**context)
            .create(
                {
                    "name": "Lead church 2027",
                    "type": "presentation",
                    "start_date": start,
                    "end_date": start + timedelta(hours=2),
                }
            )
        )
        self.assertEqual(event.name, "Lead church")
        self.assertEqual(event.lead_ids, lead)
        self.assertEqual(event.origin_id.event_id, event)
        self.assertEqual(event.origin_id.name, "Presentation Lead church 2027")
