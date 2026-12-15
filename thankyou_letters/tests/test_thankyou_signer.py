##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestThankYouSigner(AccountTestInvoicingCommon):
    """The Salesperson of the donor signs the thank you. Without one, the
    event responsible signs, then the thanker of the configuration."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.thanker = new_test_user(cls.env, "thanker", groups="base.group_user")
        cls.salesperson = new_test_user(
            cls.env, "salesperson", groups="base.group_user"
        )
        cls.event_responsible = new_test_user(
            cls.env, "event_responsible", groups="base.group_user"
        )
        cls.env["thankyou.config"].search([]).unlink()
        cls.env["thankyou.config"].create(
            {
                "min_donation_amount": 0,
                "send_mode": "auto_digital_only",
                "user_id": cls.thanker.id,
            }
        )
        cls.gift = cls.env["product.product"].create(
            {"name": "Donation", "lst_price": 50, "requires_thankyou": True}
        )

    def _thank(self, partner, **context):
        invoice = self.init_invoice(
            "out_invoice", partner=partner, products=self.gift, post=True
        )
        comm_ids = invoice.invoice_line_ids.with_context(**context).generate_thank_you()
        return self.env["partner.communication.job"].browse(comm_ids)

    def test_thanker_of_the_config_without_salesperson(self):
        self.partner_a.user_id = False
        self.assertEqual(self._thank(self.partner_a).user_id, self.thanker)

    def test_salesperson_signs(self):
        self.partner_a.user_id = self.salesperson
        self.assertEqual(self._thank(self.partner_a).user_id, self.salesperson)

    def test_salesperson_before_event_responsible(self):
        self.partner_a.user_id = self.salesperson
        comm = self._thank(self.partner_a, default_user_id=self.event_responsible.id)
        self.assertEqual(comm.user_id, self.salesperson)

    def test_event_responsible_without_salesperson(self):
        self.partner_a.user_id = False
        comm = self._thank(self.partner_a, default_user_id=self.event_responsible.id)
        self.assertEqual(comm.user_id, self.event_responsible)

    def test_salesperson_of_the_company(self):
        company = self.env["res.partner"].create(
            {
                "name": "Donor company",
                "is_company": True,
                "user_id": self.salesperson.id,
            }
        )
        contact = self.env["res.partner"].create(
            {"name": "Contact", "parent_id": company.id, "user_id": False}
        )
        self.assertEqual(self._thank(contact).user_id, self.salesperson)

    def test_archived_salesperson_is_skipped(self):
        self.partner_a.user_id = self.salesperson
        self.salesperson.active = False
        self.assertEqual(self._thank(self.partner_a).user_id, self.thanker)
