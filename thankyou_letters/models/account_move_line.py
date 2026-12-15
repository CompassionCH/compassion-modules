##############################################################################
#
#    Copyright (C) 2016 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino <ecino@compassion.ch>
#
#    The licence is in the file __manifest__.py
#
##############################################################################

import logging

from odoo import models

_logger = logging.getLogger(__name__)


class AccountInvoiceLine(models.Model):
    _inherit = "account.move.line"

    def get_donation_amount(self):
        """
        Total donated amount of the lines, in the document currency.
        Invoice lines carry the amount in price_subtotal, but donations booked
        directly on a journal entry (e.g. from a bank statement line) have no
        unit price: their amount is only in amount_currency, negative on the
        credit side. A debit line on such an entry (reversal) reduces the total.
        :return: float
        """
        total = 0.0
        for line in self:
            if line.move_id.is_invoice(include_receipts=True):
                total += line.price_subtotal
            else:
                total -= line.amount_currency
        return total

    def get_donations(self):
        """
        Gets a tuple for thank_you communication
        If more than one product, product_name is False
        :return: (total_donation_amount, product_name)
        """
        res_name = False
        total = self.get_donation_amount()
        total_string = f"{int(total):,}".replace(",", "'")

        product_names = self.mapped("product_id.thanks_name")
        if len(product_names) == 1:
            res_name = product_names[0]

        return total_string, res_name

    def create(self, vals_list):
        res = super().create(vals_list)
        res.mapped("move_id")._filter_move_to_thank(
            move_type="entry"
        ).generate_thank_you()
        return res

    def _get_unsent_communications(self):
        """Communications listing these lines and not sent yet: the thank you
        their entries point to, and any other one holding them without that
        pointer, whoever it is sent to (thank you merged at creation or
        cancelled by a merge, thank you wizard, ambassador receipts).
        """
        jobs = self.mapped("move_id.communication_id")
        jobs |= self.env["partner.communication.job"].search(
            [
                ("config_id.model_id.model", "=", self._name),
                ("state", "in", ("pending", "call", "failure")),
            ]
        )
        return jobs.filtered(
            lambda job: job.state not in ("processing", "done")
            and job.get_objects() & self
        )

    def unlink(self):
        to_refresh = self.env["partner.communication.job"]
        for thank_you_letter in self._get_unsent_communications():
            other_lines = (thank_you_letter.get_objects() - self).exists()
            if not other_lines:
                thank_you_letter.unlink()
            else:
                # The deleted lines would make the next rendering fail
                thank_you_letter.object_ids = other_lines.ids
                to_refresh |= thank_you_letter
        res = super().unlink()
        to_refresh.refresh_text()
        return res

    def generate_thank_you_job(self):
        """Queued thank you. The lines can be deleted before the job runs,
        e.g. when their bank statement line is reconciled again: the new
        lines have their own job, so the deleted ones are skipped.
        """
        lines = self.exists()
        if not lines:
            return "Donation lines deleted since the job was queued"
        return lines.generate_thank_you()

    def _get_thankyou_signer(self, partner, thankyou_config):
        """The Salesperson of the donor signs the thank you: they own the
        relationship. Without one, the event responsible (given in the context)
        signs, then the thanker of the thank you configuration.
        """
        salesperson = partner.user_id or partner.commercial_partner_id.user_id
        if salesperson.active and not salesperson.share:
            return salesperson
        return (
            self.env["res.users"].browse(self.env.context.get("default_user_id"))
            or thankyou_config.user_id
        )

    def generate_thank_you(self):
        """Creates a thankyou letter communication.
        Must be called only on a single partner at a time.
        """
        new_invoice_lines = self.filtered("product_id.requires_thankyou")
        if not new_invoice_lines:
            # Avoid generating thank you if no valid invoice lines are present
            return "Product is not thankable"

        new_communication_config = self.env.context.get("default_communication_config")
        if not new_communication_config:
            # A specific thank you only when all the donations ask for it.
            # Mixed donations (e.g. a MyCompassion basket in one invoice) get
            # the standard one: a product without a config counts as standard.
            standard_config = self.env.ref("thankyou_letters.config_thankyou_standard")
            product_configs = self.env["partner.communication.config"]
            for line in new_invoice_lines:
                product_configs |= (
                    line.product_id.partner_communication_config or standard_config
                )
            if len(product_configs) == 1:
                new_communication_config = product_configs
            else:
                _logger.info(
                    "%s thank you configs for the donations, using the standard one",
                    len(product_configs),
                )
                new_communication_config = standard_config

        # A donation line can have no partner (bank line): use the move one
        partner = self.mapped(lambda line: line.partner_id or line.move_id.partner_id)
        partner.ensure_one()

        all_thanks_config_ids = (
            self.env["partner.communication.config"]
            .search(
                [
                    ("send_mode_pref_field", "like", "thankyou_preference"),
                    # Other configs (e.g. third party letters on res.partner)
                    # share the preference field but not the model.
                    ("model_id.model", "=", self._name),
                ]
            )
            .ids
        )

        all_existing_comm = self.env["partner.communication.job"].search(
            [
                ("partner_id", "=", partner.id),
                ("state", "in", ("call", "pending")),
                ("config_id", "in", all_thanks_config_ids),
            ]
            + self.env.context.get("same_job_search", [])
        )

        all_invoice_lines = new_invoice_lines
        if all_existing_comm:
            # A pending thank you can still list a deleted line
            all_invoice_lines |= all_existing_comm.get_objects().exists()

        thankyou_config = (
            self.env["thankyou.config"].search([]).for_donation(all_invoice_lines)
        )
        generated_comms = self.env["partner.communication.job"]
        if not thankyou_config:
            return False
        for communication_config in new_communication_config | all_existing_comm.mapped(
            "config_id"
        ):
            invoice_lines = (
                new_invoice_lines
                if new_communication_config == communication_config
                else self.env[self._name]
            )

            existing_comm = all_existing_comm.filtered(
                lambda x, cf=communication_config: x.config_id.id == cf.id
            )

            if existing_comm:
                invoice_lines |= existing_comm.get_objects().exists()
            if not invoice_lines:
                # Pending thank you of another config whose lines were all
                # deleted: nothing left to thank for.
                existing_comm.cancel()
                continue
            if len(existing_comm) > 1:
                existing_comm[1:].cancel()
                existing_comm = existing_comm[:1]

            send_mode, auto_mode = thankyou_config.build_inform_mode(
                partner, communication_config.print_if_not_email
            )

            comm_vals = {
                "partner_id": partner.id,
                "config_id": communication_config.id,
                "object_ids": invoice_lines.ids,
                "need_call": thankyou_config.need_call
                or communication_config.need_call,
                "print_subject": False,
                "user_id": self._get_thankyou_signer(partner, thankyou_config).id,
                "send_mode": send_mode,
                "auto_send": auto_mode,
            }
            success_stories = invoice_lines.mapped("product_id.success_story_id")
            if success_stories:
                existing_comm = existing_comm.with_context(
                    default_success_story_id=success_stories[0].id
                )

            if existing_comm:
                existing_comm.write(comm_vals)
                existing_comm.refresh_text()
            else:
                existing_comm = existing_comm.create(comm_vals)

            if new_communication_config == communication_config:
                # Only the moves that change: rewriting the others only
                # conflicts with the jobs working on the same invoices.
                self.mapped("move_id").filtered(
                    lambda move, comm=existing_comm: move.communication_id != comm
                ).write({"communication_id": existing_comm.id})
            generated_comms += existing_comm
        return generated_comms.ids
