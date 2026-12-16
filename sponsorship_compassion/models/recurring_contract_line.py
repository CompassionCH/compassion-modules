##############################################################################
#
#    Copyright (C) 2014-2015 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Cyril Sester, Emanuel Cino
#
#    The licence is in the file __manifest__.py
#
##############################################################################

from lxml import etree

from odoo import api, fields, models

from .contracts import SPONSORSHIP_TYPE_LIST


class SponsorshipLine(models.Model):
    _inherit = "recurring.contract.line"

    contract_id = fields.Many2one(index=True)
    contract_type = fields.Selection(
        related="contract_id.type",
        readonly=True,
    )
    sponsorship_id = fields.Many2one(
        "recurring.contract",
        "Sponsorship",
        ondelete="cascade",
    )

    # A sponsorship must have a line to appear among a partner's contracts.
    @api.model_create_multi
    def create(self, vals_list):
        self.env["recurring.contract"]._check_sponsorship_details()
        return super().create(vals_list)

    def write(self, vals):
        if "contract_id" in vals:
            self.env["recurring.contract"]._check_sponsorship_details()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_managed_sponsorship(self):
        self.env["recurring.contract"]._check_sponsorship_details()

    @api.depends("contract_id.type", "product_id.categ_id")
    def _compute_amount_from_pricelist(self):
        """The pricelist only proposes the amount of a new line, the line
        amount is invoiced. Only the sponsorship price is fixed by the
        pricelist: products of exactly the Sponsorship category (not its
        sub-categories) with a pricelist item of their own, so that a change
        of that price reaches every sponsorship; a sponsor giving more gets an
        extra line of another product. In a contribution (SC, SWP) the sponsor
        chooses the sponsorship amount."""
        res = super()._compute_amount_from_pricelist()
        sponsorship_category = self.env.ref(
            "sponsorship_compassion.product_category_sponsorship"
        )
        for line in self:
            if (
                line.product_id.categ_id != sponsorship_category
                or line.contract_id.type in ("SC", "SWP")
            ):
                line.amount_from_pricelist = False
        return res

    @api.onchange("amount")
    def _onchange_contribution_amount(self):
        if self.contract_id.type in ("SC", "SWP") and self.amount and not self.quantity:
            self.quantity = 1

    @api.model
    def fields_view_get(
        self, view_id=None, view_type="form", toolbar=False, submenu=False
    ):
        """Hide field sponsorship_id for sponsorships."""
        res = super().fields_view_get(
            view_id=view_id, view_type=view_type, toolbar=toolbar, submenu=submenu
        )

        if view_type == "tree":
            s_type = self._context.get("default_type", "O")
            if "S" in s_type:
                # Remove field sponsorship_id for sponsorship contracts
                doc = etree.XML(res["arch"])
                for node in doc.xpath("//field[@name='sponsorship_id']"):
                    node.getparent().remove(node)
                res["arch"] = etree.tostring(doc)
                del res["fields"]["sponsorship_id"]

        return res

    @api.onchange("contract_type")
    def onchange_type(self):
        """Change domain of product depending on type of contract."""
        res = dict()
        sponsorship_category = self.env.ref(
            "sponsorship_compassion.product_category_sponsorship"
        ).name
        fund_category = self.env.ref(
            "sponsorship_compassion.product_category_fund"
        ).name
        if self.contract_id.type in SPONSORSHIP_TYPE_LIST:
            res["domain"] = {
                "product_id": [
                    ("categ_name", "in", [sponsorship_category, fund_category])
                ]
            }
        else:
            res["domain"] = {"product_id": [("categ_name", "!=", sponsorship_category)]}
        return res
