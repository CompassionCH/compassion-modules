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
from odoo.osv import expression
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
    # Wizard opened from a single record: a simple partner field replaces the
    # selection domain for the "Partners" source, and the selection domain of
    # the other sources is built from that record.
    source_model = fields.Char()
    source_id = fields.Many2oneReference(model_field="source_model")
    partner_id = fields.Many2one("res.partner", "Partner")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        model = self.env.context.get("active_model")
        active_ids = self.env.context.get("active_ids") or []
        if len(active_ids) == 1 and model in self._get_single_source_models():
            res.update({"source_model": model, "source_id": active_ids[0]})
            if model == "res.partner":
                res["partner_id"] = active_ids[0]
        return res

    @api.model
    def _get_single_source_models(self):
        """Models from which the wizard, opened on one record, shows a partner
        field instead of the selection domain."""
        return ["res.partner", "recurring.contract"]

    def _get_source_record(self):
        self.ensure_one()
        return self.env[self.source_model].browse(self.source_id)

    def _get_source_partner(self, record):
        """Partner set in the partner field when switching to the "Partners"
        source from the record the wizard was opened from."""
        self.ensure_one()
        if record._name == "res.partner":
            return record
        if record._name == "recurring.contract":
            return self._get_sponsorship_partners(record)[:1]
        return record.partner_id

    def _get_partner_domain(self, partner):
        """Domain on the source model (res_model) for the records of a partner."""
        self.ensure_one()
        if self.res_model == "recurring.contract":
            # Sponsorships where the partner is a recipient for the "Send to"
            # choice, as in _get_sponsorship_partners
            payer = [("partner_id", "=", partner.id)]
            correspondent = [("correspondent_id", "=", partner.id)]
            if self.partner_source == "partner_id":
                return payer
            if self.partner_source == "correspondent_id":
                return correspondent
            if self.partner_source == "send_gifts_to":
                return (
                    ["|", "&", ("send_gifts_to", "=", "partner_id")]
                    + payer
                    + ["&", ("send_gifts_to", "=", "correspondent_id")]
                    + correspondent
                )
            return ["|"] + payer + correspondent
        return [("id", "=", partner.id)]

    def _get_related_domain(self, record):
        """Domain on the source model (res_model) for the records related to
        the record the wizard was opened from, when it is neither a partner nor
        a record of res_model."""
        self.ensure_one()
        return [("id", "=", False)]

    def _get_single_source_domain(self):
        self.ensure_one()
        if self.res_model == "res.partner":
            return [("id", "=", self.partner_id.id)]
        record = self._get_source_record()
        if record._name == self.res_model:
            return [("id", "=", record.id)]
        if record._name == "res.partner":
            # The partner field may have been changed by the user
            domain = self._get_partner_domain(self.partner_id)
            if self.res_model == "recurring.contract":
                # Active sponsorships by default, the user can remove it
                domain = expression.AND(
                    [domain, [("state", "=", "active"), ("child_id", "!=", False)]]
                )
            return domain
        return self._get_related_domain(record)

    @api.model
    def _split_and_domain(self, domain):
        """Split a domain into the subdomains joined by its top-level "&"."""
        domain = expression.normalize_domain(domain)
        parts = []

        def subdomain_end(index):
            token = domain[index]
            if token == "!":
                return subdomain_end(index + 1)
            if token in ("&", "|"):
                return subdomain_end(subdomain_end(index + 1))
            return index + 1

        def collect(index):
            if domain[index] == "&":
                return collect(collect(index + 1))
            end = subdomain_end(index)
            parts.append(domain[index:end])
            return end

        collect(0)
        return [part for part in parts if part != [expression.TRUE_LEAF]]

    @api.model
    def _is_partner_subdomain(self, subdomain):
        """Whether the subdomain was set by _get_partner_domain."""
        return all(
            token in ("&", "|")
            or (
                expression.is_leaf(token)
                and token[0] in ("partner_id", "correspondent_id", "send_gifts_to")
                and token[1] == "="
            )
            for token in subdomain
        )

    @api.onchange("res_model")
    def _onchange_res_model_single_source(self):
        if not self.source_model:
            return
        record = self._get_source_record()
        if self.res_model == "res.partner" and record._name != "res.partner":
            self.partner_id = self._get_source_partner(record)
        self.selection_domain = str(self._get_single_source_domain())

    @api.onchange("partner_id")
    def _onchange_partner_single_source(self):
        if self.source_model and self.res_model == "res.partner":
            self.selection_domain = str(self._get_single_source_domain())

    @api.onchange("partner_source")
    def _onchange_partner_source_single_source(self):
        """Replace the partner part of the sponsorship domain built from the
        partner, keeping the other terms the user added."""
        if self.source_model != "res.partner" or self.res_model != (
            "recurring.contract"
        ):
            return
        other_parts = [
            part
            for part in self._split_and_domain(safe_eval(self.selection_domain or "[]"))
            if not self._is_partner_subdomain(part)
        ]
        self.selection_domain = str(
            expression.AND([self._get_partner_domain(self.partner_id)] + other_parts)
        )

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
