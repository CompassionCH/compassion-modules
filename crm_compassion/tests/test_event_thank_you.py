##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from datetime import datetime, timedelta
from unittest import SkipTest

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEventThankYou(TransactionCase):
    """The donations of an event and the other donations of the same donor are
    thanked in separate letters."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "source_id" not in cls.env["account.move"]._fields:
            raise SkipTest("account.move has no UTM without the sale module")
        cls.env["thankyou.config"].create(
            {"min_donation_amount": 0, "send_mode": "digital"}
        )
        cls.partner = cls.env["res.partner"].create(
            {"name": "Event thank you donor", "country_id": cls.env.ref("base.ch").id}
        )
        cls.product = cls.env["product.product"].create(
            {
                "name": "Event thank you donation",
                "type": "service",
                "list_price": 40,
                "requires_thankyou": True,
                "thanks_name": "the event thank you fund",
            }
        )
        now = datetime.now()
        cls.event = cls.env["crm.event.compassion"].create(
            {
                "name": "Thank you test concert",
                "type": "concert",
                "start_date": now,
                "end_date": now + timedelta(days=1),
                "hold_start_date": now.date(),
                "user_id": cls.env.uid,
            }
        )
        group = cls.env["recurring.contract.group"].create(
            {
                "partner_id": cls.partner.id,
                "advance_billing_months": 1,
                "recurring_value": 1,
                "recurring_unit": "month",
            }
        )
        pricelist = cls.env["product.pricelist"].create(
            {"name": "Event thank you pricelist"}
        )
        cls.contract = cls.env["recurring.contract"].create(
            {
                "type": "O",
                "partner_id": cls.partner.id,
                "group_id": group.id,
                "pricelist_id": pricelist.id,
                "origin_id": cls.event.origin_id.id,
                "contract_line_ids": [
                    (0, 0, {"product_id": cls.product.id, "amount": 40.0})
                ],
            }
        )

    def _invoice_lines(self, contracts, **move_vals):
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
                "invoice_line_ids": [
                    (
                        0,
                        0,
                        {
                            "product_id": self.product.id,
                            "price_unit": 40,
                            "contract_id": contract.id,
                        },
                    )
                    for contract in contracts
                ],
                **move_vals,
            }
        )
        invoice.action_post()
        return invoice.invoice_line_ids

    def _thank(self, lines):
        return self.env["partner.communication.job"].browse(lines.generate_thank_you())

    def test_contract_donation_beside_event_donation(self):
        no_contract = self.env["recurring.contract"]
        lines = self._invoice_lines(
            [self.contract, no_contract], source_id=self.event.source_id.id
        )
        contract_line = lines.filtered("contract_id")
        jobs = self._thank(lines)
        self.assertEqual(len(jobs), 2)
        event_job = jobs.filtered("event_id")
        self.assertEqual(event_job.event_id, self.event)
        self.assertEqual(event_job.get_objects(), lines - contract_line)
        self.assertEqual((jobs - event_job).get_objects(), contract_line)

    def test_contract_line_with_event_from_history(self):
        line = self._invoice_lines([self.contract])
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_move_line SET event_id = %s WHERE id = %s",
            [self.event.id, line.id],
        )
        self.env.invalidate_all()
        self.assertEqual(line.event_id, self.event)
        job = self._thank(line)
        self.assertEqual(job.get_objects(), line)
        self.assertFalse(job.event_id)
        self.assertFalse(line.event_id)

    def test_contract_donation_after_pending_event_letter(self):
        no_contract = self.env["recurring.contract"]
        event_line = self._invoice_lines(
            [no_contract], source_id=self.event.source_id.id
        )
        event_job = self._thank(event_line)
        self.assertEqual(event_job.event_id, self.event)
        self.assertEqual(event_job.state, "pending")
        contract_line = self._invoice_lines([self.contract])
        job = self._thank(contract_line)
        self.assertEqual(len(job), 1)
        self.assertNotEqual(job, event_job)
        self.assertFalse(job.event_id)
        self.assertEqual(job.get_objects(), contract_line)
        self.assertEqual(event_job.get_objects(), event_line)
