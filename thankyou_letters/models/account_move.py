##############################################################################
#
#    Copyright (C) 2016-2022 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino <ecino@compassion.ch>
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import logging
from collections import OrderedDict

from odoo import fields, models

logger = logging.getLogger(__name__)


class AccountInvoice(models.Model):
    _inherit = "account.move"

    communication_id = fields.Many2one(
        "partner.communication.job",
        "Thank you letter",
        ondelete="set null",
        readonly=True,
        copy=False,
    )
    avoid_thankyou_letter = fields.Boolean(
        help="Check to disable thank you letter for donation",
    )

    def _invoice_paid_hook(self):
        """Generate a Thank you Communication when invoice is a donation
        (no sponsorship product inside)
        """
        res = super()._invoice_paid_hook()
        invoices = self._filter_move_to_thank(move_type="out_invoice")
        invoices.generate_thank_you()
        return res

    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        to_thank = posted._filter_move_to_thank(move_type="entry")
        to_thank.generate_thank_you()
        return posted

    def write(self, vals):
        res = super().write(vals)
        if "line_ids" in vals:
            to_thank = self._filter_move_to_thank(move_type="entry")
            to_thank.generate_thank_you()
        return res

    def button_draft(self):
        res = super().button_draft()
        self.filtered("communication_id").cancel_thankyou_letter()
        return res

    def _compute_payment_state(self):
        """When a paid invoice is open again, remove it from its thank you
        letter not sent yet. One job for all the invoices: a payment can cover
        several donations of the same letter."""
        received = self.filtered(lambda move: move.id and move._is_donation_received())
        res = super()._compute_payment_state()
        reopened = received.filtered(
            lambda move: not move._is_donation_received()
            and move.communication_id.state in ("pending", "call", "failure")
        )
        if reopened:
            reopened.with_delay_sh(
                "_cancel_unpaid_thankyou_letter",
                channel="root.thankyou_letters",
                priority=50,
            )
        return res

    def _is_donation_received(self):
        """Whether the donor can be thanked. An invoice in payment is received:
        it is only waiting for its bank line. A journal entry has no payment."""
        self.ensure_one()
        return not self.is_invoice(include_receipts=True) or self.payment_state in (
            "paid",
            "in_payment",
        )

    def _cancel_unpaid_thankyou_letter(self):
        """Queued when invoices are open again. The ones paid again before the
        job runs keep their letter, the deleted ones are skipped."""
        self.exists().filtered(
            lambda move: not move._is_donation_received()
        ).cancel_thankyou_letter()

    def group_by_partner(self):
        """Returns a dict with {partner_id: invoices}"""
        res = dict()
        for partner in self.mapped("partner_id"):
            res[partner.id] = self.filtered(
                lambda i, _partner=partner: i.partner_id == _partner
            )
        return OrderedDict(
            sorted(
                res.items(),
                key=lambda t: sum(t[1].mapped("amount_total")),
                reverse=True,
            )
        )

    def generate_thank_you(self):
        """Creates a thankyou letter communication."""
        partners = self.mapped("partner_id").filtered(
            lambda p: p.thankyou_preference != "none"
        )
        for partner in partners.mapped("commercial_partner_id"):
            # A donation line without partner (bank line booked without one)
            # or with a contact of the donor is thanked to the move partner.
            move_lines = self.mapped("line_ids").filtered(
                lambda line, p_partner=partner: (
                    line.partner_id or line.move_id.partner_id
                ).commercial_partner_id
                == p_partner
                and line.product_id.requires_thankyou
            )
            # One job per contact: a thank you is written for a single partner
            for line_partner in move_lines.mapped(
                lambda line: line.partner_id or line.move_id.partner_id
            ):
                partner_lines = move_lines.filtered(
                    lambda line, lp=line_partner: (
                        line.partner_id or line.move_id.partner_id
                    )
                    == lp
                )
                partner_lines.with_delay_sh(
                    "generate_thank_you_job",
                    channel="root.thankyou_letters",
                    priority=50,
                    identity_key=f"thank_you_for_lines_{partner_lines.ids}",
                )

    def cancel_thankyou_letter(self):
        """Delete the pending thank you of these entries and queue a new one
        for the donations of the other entries it was also for, which are
        still posted. Called by button_draft (and through it button_cancel,
        unlink of posted entries, action_draft of payments) and by the job
        queued by _compute_payment_state.
        """
        lines = self.line_ids
        # One thank you per recipient, but the entry points to the last one:
        # the linked ones are always cancelled, whatever their config, the
        # others only when they are thank you letters.
        linked = self.communication_id.filtered(
            lambda comm: comm.state not in ("done", "cancel")
        )
        others = lines._get_unsent_communications().filtered(
            lambda comm: comm.state != "cancel"
            and "thankyou_preference" in (comm.config_id.send_mode_pref_field or "")
        )
        thank_you_letters = linked | others
        for comm in thank_you_letters:
            remaining_lines = (
                (comm.get_objects() - lines)
                .exists()
                .filtered(lambda line: line.parent_state == "posted")
            )
            comm.unlink()
            if remaining_lines:
                # Refresh donation receipt
                remaining_lines.with_delay_sh(
                    "generate_thank_you_job",
                    channel="root.thankyou_letters",
                    priority=50,
                    identity_key=f"thank_you_for_lines_{remaining_lines.ids}",
                )

    def _filter_move_to_thank(self, move_type=None):
        """
        Given a recordset of paid invoices, return only those that have
        to be thanked.
        :return: account.invoice recordset
        """
        return self.filtered(
            lambda i: not i.avoid_thankyou_letter
            and any(i.line_ids.mapped("product_id.requires_thankyou"))
            and (not i.communication_id or i.communication_id.state == "pending")
            and (not move_type or i.move_type == move_type)
            and i.state == "posted"
            and (i.payment_state == "paid" or i.move_type == "entry")
        )
