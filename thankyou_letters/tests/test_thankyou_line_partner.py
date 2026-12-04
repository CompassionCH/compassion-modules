##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestThankYouLinePartner(AccountTestInvoicingCommon):
    """T3707: the donation line of a bank booking can have no partner, or a
    contact of the donor. The thank you goes to the partner of the move.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.neutral_config = cls.env["thankyou.config"].create(
            {"min_donation_amount": 0, "send_mode": "auto_digital_only"}
        )
        cls.donation = cls.env["product.product"].create(
            {"name": "Water for children", "lst_price": 200, "requires_thankyou": True}
        )
        cls.contact = cls.env["res.partner"].create(
            {"name": "Contact of A", "parent_id": cls.partner_a.id, "type": "other"}
        )

    def _donation_entry(self, *line_partners):
        income = self.company_data["default_account_revenue"]
        bank = self.company_data["default_journal_bank"].default_account_id
        move = self.env["account.move"].create(
            {
                "move_type": "entry",
                "journal_id": self.company_data["default_journal_misc"].id,
                "partner_id": self.partner_a.id,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": bank.id,
                            "partner_id": self.partner_a.id,
                            "debit": 100 * len(line_partners),
                        }
                    ),
                ]
                + [
                    Command.create(
                        {
                            "account_id": income.id,
                            "partner_id": line_partner.id,
                            "product_id": self.donation.id,
                            "credit": 100,
                        }
                    )
                    for line_partner in line_partners
                ],
            }
        )
        return move, move.line_ids.filtered("product_id")

    def _generate(self, move):
        """Lines queued by the move, one list per queued job."""
        Line = type(self.env["account.move.line"])
        with patch.object(Line, "with_delay_sh", autospec=True) as queue:
            move.generate_thank_you()
        return [call.args[0] for call in queue.call_args_list]

    def test_line_without_partner_is_thanked_to_move_partner(self):
        move, lines = self._donation_entry(self.env["res.partner"])
        self.assertFalse(lines.partner_id)

        comm = self.env["partner.communication.job"].browse(lines.generate_thank_you())

        self.assertEqual(comm.partner_id, self.partner_a)
        self.assertEqual(comm.get_objects(), lines)

    def test_move_queues_line_without_partner(self):
        move, lines = self._donation_entry(self.env["res.partner"])

        self.assertEqual(self._generate(move), [lines])

    def test_move_queues_line_of_a_contact_of_the_donor(self):
        move, lines = self._donation_entry(self.contact)
        self.assertEqual(lines.partner_id.commercial_partner_id, self.partner_a)

        self.assertEqual(self._generate(move), [lines])
        comm = self.env["partner.communication.job"].browse(lines.generate_thank_you())
        self.assertEqual(comm.partner_id, self.contact)

    def test_language_rule_of_donor_applies_to_line_without_partner(self):
        self.partner_a.lang = "en_US"
        rule = self.env["thankyou.config"].create(
            {
                "min_donation_amount": 50,
                "send_mode": "auto_digital_only",
                "lang": "en_US",
            }
        )
        move, lines = self._donation_entry(self.env["res.partner"])

        config = (self.neutral_config | rule).for_donation(lines)

        self.assertEqual(config, rule)

    def test_reset_to_draft_cancels_the_thank_you_of_every_recipient(self):
        """One thank you per recipient, the entry points to the last one."""
        move, lines = self._donation_entry(self.partner_a, self.contact)
        move.action_post()
        comms = self.env["partner.communication.job"]
        for line in lines:
            comms |= self.env["partner.communication.job"].browse(
                line.generate_thank_you()
            )
        self.assertEqual(len(comms), 2)

        Line = type(self.env["account.move.line"])
        with patch.object(Line, "with_delay_sh", autospec=True):
            move.button_draft()

        self.assertFalse(comms.exists())

    def test_reset_to_draft_cancels_linked_letter_of_any_config(self):
        """The letter an entry points to is cancelled whatever the preference
        field of its config (product with its own thank you config)."""
        config = self.env.ref("thankyou_letters.config_thankyou_standard").copy(
            {"send_mode_pref_field": False}
        )
        self.donation.partner_communication_config = config
        move, lines = self._donation_entry(self.partner_a)
        move.action_post()
        comm = self.env["partner.communication.job"].browse(lines.generate_thank_you())
        self.assertEqual(comm.config_id, config)
        self.assertEqual(move.communication_id, comm)

        Line = type(self.env["account.move.line"])
        with patch.object(Line, "with_delay_sh", autospec=True):
            move.button_draft()

        self.assertFalse(comm.exists())
