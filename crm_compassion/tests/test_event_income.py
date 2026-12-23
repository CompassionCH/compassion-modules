##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from datetime import datetime, timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEventIncome(TransactionCase):
    """The donations booked directly from a bank statement line, without
    invoice, are income of their event."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"].sudo()
        params.set_param("crm_compassion.analytic_event_types", False)
        params.set_param("crm_compassion.analytic_event_plan_id", False)
        now = datetime.now()
        cls.event = cls.env["crm.event.compassion"].create(
            {
                "name": "Income test run",
                "type": "sport",
                "start_date": now,
                "end_date": now + timedelta(days=1),
                "hold_start_date": now.date(),
                "user_id": cls.env.uid,
            }
        )
        cls.donor = cls.env["res.partner"].create({"name": "Income test donor"})
        cls.journal = cls.env["account.journal"].create(
            {"name": "Income test bank", "code": "TINC", "type": "bank"}
        )
        account_obj = cls.env["account.account"]
        cls.income_account = account_obj.create(
            {
                "name": "Income test donations",
                "code": "TINC30",
                "account_type": "income",
            }
        )
        cls.expense_account = account_obj.create(
            {
                "name": "Income test costs",
                "code": "TINC60",
                "account_type": "expense",
            }
        )
        cls.contract = cls._create_contract()

    @classmethod
    def _create_contract(cls):
        group = cls.env["recurring.contract.group"].create({"partner_id": cls.donor.id})
        product = cls.env["product.product"].create(
            {"name": "Income test sponsorship", "type": "service"}
        )
        return cls.env["recurring.contract"].create(
            {
                "type": "O",
                "partner_id": cls.donor.id,
                "group_id": group.id,
                "origin_id": cls.event.origin_id.id,
                "contract_line_ids": [
                    (0, 0, {"product_id": product.id, "amount": 40.0})
                ],
            }
        )

    def _bank_line(self, amount, account=None, **vals):
        """A bank statement line whose suspense line is booked on an account,
        as the reconciliation does."""
        statement_line = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.journal.id,
                "date": fields.Date.today(),
                "amount": amount,
                "payment_ref": "Income test",
                "partner_id": self.donor.id,
            }
        )
        line = statement_line.move_id.line_ids.filtered(
            lambda line: line.account_id == self.journal.suspense_account_id
        )
        line.with_context(skip_account_move_synchronization=True).write(
            {
                "account_id": (account or self.income_account).id,
                "analytic_distribution": {str(self.event.analytic_id.id): 100},
                **vals,
            }
        )
        return line

    def test_bank_donations_are_income(self):
        donation = self._bank_line(100)
        self.assertEqual(donation.event_id, self.event)
        self.assertEqual(self.event.total_income, 100)
        self.assertEqual(self.event.income_line_ids, donation)
        self.assertEqual(self.event.balance, 100)

    def test_bank_refund_is_deducted_once(self):
        donation = self._bank_line(100)
        self._bank_line(-30)
        self.assertEqual(self.event.income_line_ids, donation)
        self.assertEqual(self.event.total_income, 100)
        self.assertEqual(self.event.total_expense, 30)
        self.assertEqual(self.event.balance, 70)

    def test_other_bank_lines_are_not_income(self):
        expense = self._bank_line(-20, account=self.expense_account)
        self.assertEqual(expense.event_id, self.event)
        self._bank_line(40, contract_id=self.contract.id)
        self.assertEqual(self.event.total_income, 0)
        self.assertFalse(self.event.income_line_ids)

    def test_bank_donation_back_to_draft_is_not_income(self):
        donation = self._bank_line(100)
        self.assertEqual(self.event.total_income, 100)
        donation.move_id.button_draft()
        self.assertEqual(self.event.total_income, 0)
        donation.move_id.action_post()
        self.assertEqual(self.event.total_income, 100)
