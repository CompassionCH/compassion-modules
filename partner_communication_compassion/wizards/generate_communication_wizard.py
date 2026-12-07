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

from odoo import api, fields, models
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)


class GenerateCommunicationWizard(models.TransientModel):
    _inherit = "partner.communication.generate.wizard"

    sponsorship_ids = fields.Many2many(
        "recurring.contract", string="Sponsorships", compute="_compute_sponsorships"
    )
    res_model = fields.Selection(
        [("res.partner", "Partners"), ("recurring.contract", "Sponsorships")],
        "Source",
        default="res.partner",
        required=True,
    )
    partner_source = fields.Selection(
        [
            ("partner_id", "Payer"),
            ("send_gifts_to", "Gift payer"),
            ("correspondent_id", "Correspondent"),
            ("both", "Payer and correspondent"),
        ],
        "Send to",
        default="correspondent_id",
        required=True,
    )
    # Remove domain filter and handle it in the view
    model_id = fields.Many2one(domain=[], readonly=False, required=True)

    def _get_sponsorship_partners(self, sponsorship):
        """Partners that must receive a communication for the given sponsorship,
        according to the "Send to" choice."""
        self.ensure_one()
        if self.partner_source == "both":
            return sponsorship.partner_id | sponsorship.correspondent_id
        if self.partner_source == "send_gifts_to":
            return sponsorship.mapped(sponsorship.send_gifts_to)
        return sponsorship[self.partner_source]

    def _get_partner_sponsorships(self):
        """Group the selected sponsorships by recipient partner.
        :return: dict {partner: sponsorships}, one entry per partner
        """
        self.ensure_one()
        partner_sponsorships = {}
        for sponsorship in self.sponsorship_ids:
            for partner in self._get_sponsorship_partners(sponsorship):
                partner_sponsorships.setdefault(partner, self.env["recurring.contract"])
                partner_sponsorships[partner] |= sponsorship
        return partner_sponsorships

    def _compute_progress(self):
        # Filter wizards related to "recurring.contract"
        s_wizards = self.filtered(lambda w: w.res_model == "recurring.contract")

        for wizard in s_wizards:
            # If a scheduled date is set, set progress to 100% directly
            if wizard.scheduled_date:
                wizard.progress = 100
            else:
                # One communication is generated per partner
                num_partners = len(wizard._get_partner_sponsorships())
                wizard.progress = (
                    float(len(wizard.communication_ids)) / (num_partners or 1) * 100
                )

        # Process remaining wizards explicitly without repeating
        remaining_wizards = self - s_wizards

        for wizard in remaining_wizards:
            super(GenerateCommunicationWizard, wizard)._compute_progress()
        return

    ##########################################################################
    #                             VIEW CALLBACKS                             #
    ##########################################################################
    @api.depends("selection_domain", "res_model", "partner_source")
    def _compute_partners(self):
        for wizard in self:
            if wizard.res_model == "recurring.contract":
                if wizard.selection_domain:
                    wizard.sponsorship_ids = self.env["recurring.contract"].search(
                        safe_eval(wizard.selection_domain)
                    )
                    wizard.partner_ids = self.env["res.partner"].concat(
                        *wizard._get_partner_sponsorships()
                    )
            else:
                super(GenerateCommunicationWizard, wizard)._compute_partners()
        return

    @api.depends("selection_domain", "res_model")
    def _compute_sponsorships(self):
        if self.res_model == "recurring.contract" and self.selection_domain:
            self.sponsorship_ids = self.env["recurring.contract"].search(
                safe_eval(self.selection_domain)
            )
        else:
            self.sponsorship_ids = False

    def generate_communications(self, async_mode=True):
        """Create the communication records"""
        if self.res_model == "recurring.contract":
            # One communication per partner, grouping all his sponsorships
            for partner, sponsorships in self._get_partner_sponsorships().items():
                vals = {
                    "partner_id": partner.id,
                    "object_ids": sponsorships.ids,
                    "config_id": self.model_id.id,
                }
                if self.send_mode:
                    vals.update(
                        {
                            "send_mode": self.send_mode,
                            "auto_send": False,
                        }
                    )
                options = {"force_language": self.force_language}
                if async_mode or self.scheduled_date:
                    self.with_delay_sh(
                        "create_communication",
                        vals,
                        options,
                        eta=self.scheduled_date,
                        channel="root.partner_communication",
                        priority=50,
                        identity_key=(
                            f"{self._name}.create_comm.sponsorship_partner."
                            f"{self.model_id.id}.{partner.id}"
                        ),
                    )
                else:
                    self.create_communication(vals, options)
            return True
        else:
            return super().generate_communications(async_mode)
