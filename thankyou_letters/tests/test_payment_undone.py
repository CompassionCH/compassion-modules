##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from odoo.addons.account.models.account_move import AccountMove

from .common import ThankYouCase


@tagged("post_install", "-at_install")
class TestPaymentUndone(ThankYouCase):
    """A donor is not thanked for a donation whose payment is undone before the
    thank you is sent."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["thankyou.config"].create(
            {"min_donation_amount": 0, "send_mode": "digital"}
        )
        cls.journal = cls.company_data["default_journal_bank"]
        cls.donor = cls.env["res.partner"].create(
            {"name": "Payment undone donor", "country_id": cls.env.ref("base.ch").id}
        )
        cls.product = cls.env["product.product"].create(
            {
                "name": "Payment undone donation",
                "type": "service",
                "requires_thankyou": True,
                "thanks_name": "the payment undone fund",
            }
        )

    def setUp(self):
        """The queued jobs are kept, to run them when the test asks for it."""
        super().setUp()
        self.jobs = []

        def with_delay_sh(records, method, *args, **_delay_args):
            self.jobs.append((records, method, args))

        self.startPatcher(
            patch.object(self.env.registry["base"], "with_delay_sh", with_delay_sh)
        )

    def _run_jobs(self):
        """Run the jobs of the donations, not the sending of the letters."""
        self.env.flush_all()
        while self.jobs:
            records, method, args = self.jobs.pop(0)
            if records._name in ("account.move", "account.move.line"):
                getattr(records, method)(*args)
                self.env.flush_all()

    def _invoice(self, amount):
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.donor.id,
                "invoice_line_ids": [
                    (
                        0,
                        0,
                        {
                            "product_id": self.product.id,
                            "price_unit": amount,
                            "tax_ids": [(5, 0, 0)],
                        },
                    )
                ],
            }
        )
        invoice.action_post()
        return invoice

    def _receivable(self, invoice):
        return invoice.line_ids.filtered(
            lambda line: line.account_id.account_type == "asset_receivable"
        )

    def _pay(self, invoice):
        """Reconcile the invoice with a bank statement line."""
        receivable = self._receivable(invoice)
        statement_line = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.journal.id,
                "date": fields.Date.today(),
                "amount": invoice.amount_total,
                "payment_ref": "Payment undone",
                "partner_id": self.donor.id,
            }
        )
        payment = statement_line.move_id.line_ids.filtered(
            lambda line: line.account_id == self.journal.suspense_account_id
        )
        payment.with_context(skip_account_move_synchronization=True).write(
            {"account_id": receivable.account_id.id}
        )
        (payment | receivable).reconcile()
        self.assertEqual(invoice.payment_state, "paid")

    def _undo_payment(self, invoice):
        self._receivable(invoice).remove_move_reconcile()
        self.assertEqual(invoice.payment_state, "not_paid")

    def _thanked_invoice(self, amount):
        invoice = self._invoice(amount)
        self._pay(invoice)
        self._run_jobs()
        self.assertEqual(invoice.communication_id.state, "pending")
        self.assertIn(invoice.invoice_line_ids, invoice.communication_id.get_objects())
        return invoice

    def _letters(self):
        return self.env["partner.communication.job"].search(
            [("partner_id", "=", self.donor.id)]
        )

    def test_payment_undone_cancels_letter(self):
        invoice = self._thanked_invoice(50)
        self._undo_payment(invoice)
        self._run_jobs()
        self.assertFalse(self._letters())
        self.assertFalse(invoice.communication_id)

    def test_other_donation_of_the_letter_is_still_thanked(self):
        kept = self._thanked_invoice(50)
        undone = self._thanked_invoice(30)
        self.assertEqual(kept.communication_id, undone.communication_id)
        self._undo_payment(undone)
        self._run_jobs()
        letter = self._letters()
        self.assertEqual(len(letter), 1)
        self.assertEqual(letter.get_objects(), kept.invoice_line_ids)
        self.assertEqual(kept.communication_id, letter)

    def test_donations_of_one_letter_undone_together(self):
        invoices = self._thanked_invoice(50) | self._thanked_invoice(30)
        self.assertEqual(len(invoices.communication_id), 1)
        self._receivable(invoices).remove_move_reconcile()
        self._run_jobs()
        self.assertEqual(set(invoices.mapped("payment_state")), {"not_paid"})
        self.assertFalse(self._letters())

    def test_payment_undone_before_the_letter_is_written(self):
        invoice = self._invoice(50)
        self._pay(invoice)
        self._undo_payment(invoice)
        self._run_jobs()
        self.assertFalse(self._letters())

    def test_letter_in_failure_is_cancelled(self):
        invoice = self._thanked_invoice(50)
        invoice.communication_id.state = "failure"
        self._undo_payment(invoice)
        self._run_jobs()
        self.assertFalse(self._letters())

    def test_invoice_deleted_before_the_cancellation(self):
        invoice = self._thanked_invoice(50)
        self._undo_payment(invoice)
        self.env.flush_all()
        invoice.button_draft()
        invoice.with_context(force_delete=True).unlink()
        self._run_jobs()
        self.assertFalse(self._letters())

    def test_invoice_in_payment_keeps_letter(self):
        """The bank line of the payment is no longer matched: the invoice waits
        for it, still reconciled with the payment. The letter is cancelled when
        the payment is undone too."""
        invoice = self._thanked_invoice(50)
        letter = invoice.communication_id

        def compute_in_payment(moves):
            moves.payment_state = "in_payment"

        with patch.object(AccountMove, "_compute_payment_state", compute_in_payment):
            self.env.add_to_compute(invoice._fields["payment_state"], invoice)
            self.assertEqual(invoice.payment_state, "in_payment")
            self._run_jobs()
        self.assertEqual(self._letters(), letter)
        self._undo_payment(invoice)
        self._run_jobs()
        self.assertFalse(self._letters())

    def test_sent_letter_is_kept(self):
        invoice = self._thanked_invoice(50)
        letter = invoice.communication_id
        letter.state = "done"
        self._undo_payment(invoice)
        self._run_jobs()
        self.assertEqual(self._letters(), letter)
        self.assertEqual(letter.state, "done")

    def test_invoice_paid_again_keeps_letter(self):
        """The payment is undone and registered again before the cancellation."""
        invoice = self._thanked_invoice(50)
        letter = invoice.communication_id
        self._undo_payment(invoice)
        self._pay(invoice)
        self._run_jobs()
        self.assertEqual(self._letters(), letter)
        self.assertEqual(letter.get_objects(), invoice.invoice_line_ids)
