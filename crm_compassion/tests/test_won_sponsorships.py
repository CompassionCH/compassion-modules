from datetime import datetime

from odoo.addons.sponsorship_compassion.tests.test_contract_origin import (
    WonSponsorshipsCase,
    load_migration,
)


class TestEventWonSponsorships(WonSponsorshipsCase):
    def setUp(self):
        super().setUp()
        now = datetime.now()
        vals = {
            "type": "meeting",
            "start_date": now,
            "end_date": now,
            "hold_start_date": now.date(),
            "planned_sponsorships": 0,
            "user_id": self.env.uid,
        }
        self.event = self.env["crm.event.compassion"].create(
            dict(vals, name="Won sponsorships event")
        )
        self.other_event = self.env["crm.event.compassion"].create(
            dict(vals, name="Won sponsorships other event")
        )
        self.contract = self.create_contract(self.event.origin_id)

    def test_moving_last_sponsorship_to_another_event(self):
        self.assertEqual(self.event.won_sponsorships, 1)
        self.contract.origin_id = self.other_event.origin_id
        self.assertEqual(self.event.won_sponsorships, 0)
        self.assertEqual(self.event.conversion_rate, 0.0)
        self.assertEqual(self.other_event.won_sponsorships, 1)

    def test_migration_refreshes_stale_event(self):
        self.contract.origin_id = self.other_event.origin_id
        self.set_stale_count("recurring_contract_origin", self.event.origin_id)
        self.set_stale_count("crm_event_compassion", self.event)
        self.assertEqual(self.event.won_sponsorships, 1)
        migration = load_migration("crm_compassion", "18.0.1.0.2")
        migration._refresh_won_sponsorships(self.env)
        self.assertEqual(self.event.origin_id.won_sponsorships, 0)
        self.assertEqual(self.event.won_sponsorships, 0)
        self.assertEqual(self.event.conversion_rate, 0.0)
        self.assertEqual(self.other_event.won_sponsorships, 1)
        self.assertEqual(self.other_event.conversion_rate, 100.0)
