##############################################################################
#
#    Copyright (C) 2017 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino <ecino@compassion.ch>
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)


class GenerateCommunicationWizard(models.TransientModel):
    _inherit = "partner.communication.generate.wizard"

    success_story_id = fields.Many2one(
        "success.story",
        "Success Story",
        domain=[("type", "=", "story")],
        readonly=False,
    )
    print_subject = fields.Boolean(default=True)
    print_header = fields.Boolean()

    # A single Many2many field for selecting one or multiple invoices
    selected_move_line_ids = fields.Many2many(
        "account.move.line",
        string="Invoices",
        help="User-selected invoices for communication generation.",
    )
    res_model = fields.Selection(
        selection_add=[("account.move", "Invoices")],
        ondelete={"account.move": "cascade"},
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if self.env.context.get("active_model") == "account.move":
            invoice_ids = self.env.context.get("active_ids", [])
            if invoice_ids:
                invoices = self.env["account.move"].browse(invoice_ids)
                res["res_model"] = "account.move"
                # Pre-fill selected_move_line_ids with the chosen invoice IDs
                res["selected_move_line_ids"] = [
                    (6, 0, self._get_product_lines(invoices).ids)
                ]
        return res

    @api.model
    def _get_single_source_models(self):
        return super()._get_single_source_models() + ["account.move"]

    def _get_partner_domain(self, partner):
        if self.res_model == "account.move":
            return [("partner_id", "=", partner.id), ("move_type", "=", "out_invoice")]
        return super()._get_partner_domain(partner)

    def _get_related_domain(self, record):
        if self.res_model == "account.move" and record._name == "recurring.contract":
            return [
                ("line_ids.contract_id", "=", record.id),
                ("move_type", "=", "out_invoice"),
            ]
        if self.res_model == "recurring.contract" and record._name == "account.move":
            return [("id", "in", record.line_ids.contract_id.ids)]
        return super()._get_related_domain(record)

    @api.model
    def _get_product_lines(self, moves):
        """Only the invoice (product) lines carry the object of a communication,
        not the receivable, tax or journal entry lines."""
        return moves.invoice_line_ids.filtered(
            lambda line: line.display_type == "product"
        )

    @api.model
    def _get_line_partner(self, lines):
        return lines.mapped(lambda line: line.partner_id or line.move_id.partner_id)

    @api.depends("selected_move_line_ids")
    def _compute_communication_count(self):
        return super()._compute_communication_count()

    def _get_communication_count(self):
        if self.res_model == "account.move":
            # One communication per invoice line
            return len(self.selected_move_line_ids)
        return super()._get_communication_count()

    @api.depends("selection_domain", "res_model")
    def _compute_partners(self):
        if self.res_model == "account.move":
            # For invoices, we need to compute partners from selected move lines
            moves = self.env["account.move"].search(safe_eval(self.selection_domain))
            lines = self._get_product_lines(moves)
            self.selected_move_line_ids = [(6, 0, lines.ids)]
            self.partner_ids = [(6, 0, self._get_line_partner(lines).ids)]
            return True
        else:
            return super()._compute_partners()

    def generate_communications(self, async_mode=True):
        if self.res_model == "account.move":
            if not self.selected_move_line_ids:
                raise UserError(
                    _(
                        "No invoice line found: select customer invoices "
                        "(not accounting entries)."
                    )
                )

            # Generate communications for each invoice
            generated = False
            for move_line in self.selected_move_line_ids:
                partner = move_line.partner_id or move_line.move_id.partner_id
                if not partner:
                    _logger.warning(
                        "Skipping communication for move line %s: no partner",
                        move_line.id,
                    )
                    continue
                generated = True
                vals = {
                    "partner_id": partner.id,
                    "object_ids": move_line.id,
                    "config_id": self.model_id.id,
                }
                if self.send_mode:
                    vals.update({"send_mode": self.send_mode, "auto_send": False})
                options = {"force_language": self.force_language}

                if async_mode or self.scheduled_date:
                    self.with_delay_sh(
                        "create_communication",
                        vals,
                        options,
                        channel="root.partner_communication",
                        eta=self.scheduled_date,
                        priority=50,
                        identity_key=f"{self._name}.create_comm.invoice.{move_line.id}",
                    )
                else:
                    self.create_communication(vals, options)

            if not generated:
                raise UserError(
                    _(
                        "The selected lines have no partner to send to: select "
                        "customer invoices (not accounting entries)."
                    )
                )
            return True
        else:
            return super().generate_communications(async_mode)

    def generate(self):
        return super(
            GenerateCommunicationWizard,
            self.with_context(
                default_print_subject=self.print_subject,
                default_print_header=self.print_header,
                default_success_story_id=self.success_story_id.id,
            ),
        ).generate()
