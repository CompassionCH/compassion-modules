##############################################################################
#
#    Copyright (C) 2016 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino <ecino@compassion.ch>
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import math

from odoo import _, api, fields, models


class GiftThresholdSettings(models.Model):
    """Settings configuration for Compassion Gifts."""

    _name = "gift.threshold.settings"
    _description = "Gift Thresholds"

    gift_type_id = fields.Many2one("sponsorship.gift.type", "Gift type", required=True)
    min_amount = fields.Float()
    max_amount = fields.Float()
    gift_frequency = fields.Integer()
    yearly_threshold = fields.Boolean()
    currency_id = fields.Many2one(
        "res.currency",
        "Currency",
        required=True,
        default=lambda self: self.env.ref("base.USD"),
        help="The rule in USD holds the official limits. A rule in another "
        "currency replaces it for the companies and gifts in that currency.",
    )
    product_id = fields.Many2one("product.product", "Product", required=False)

    _sql_constraints = [
        (
            "unique_gift_threshold",
            "unique(gift_type_id, currency_id)",
            "You already have a threshold rule for this gift in this currency",
        )
    ]

    @api.model
    def _get_rule(self, gift_type, currency):
        """The rule of the gift type in the currency, else its official rule
        (in USD), else its first one. Its amounts are in its own currency."""
        rules = self.search([("gift_type_id", "=", gift_type.id)])
        return self._pick(rules, currency)

    @api.model
    def _get_rules(self, currency):
        """One rule per gift type, as _get_rule picks it."""
        rules = self.search([], order="id")
        result = self.browse()
        for gift_type in rules.gift_type_id:
            result |= self._pick(
                rules.filtered(lambda r, t=gift_type: r.gift_type_id == t), currency
            )
        return result

    @api.model
    def _pick(self, rules, currency):
        usd = self.env.ref("base.USD")
        return (
            rules.filtered(lambda r: r.currency_id == currency)[:1]
            or rules.filtered(lambda r: r.currency_id == usd)[:1]
            or rules.sorted("id")[:1]
        )

    @staticmethod
    def _get_selection_label(selection_values, key):
        if not key:
            return ""
        return dict(selection_values).get(key, key)

    def get_sponsorship_gift_labels(self):
        return self._get_selection_label(
            self.get_sponsorship_gifts(), self.sponsorship_gift_type
        )

    def get_gift_type_label(self):
        return self._get_selection_label(self.get_gift_types(), self.gift_type)

    def get_amount_range_label(self, company, date):
        def ceiling(amount):
            converted = self.currency_id._convert(
                from_amount=amount,
                to_currency=company.currency_id,
                company=company,
                date=date,
                round=False,
            )
            return int(math.ceil(converted))

        min_amount = ceiling(self.min_amount)
        max_amount = ceiling(self.max_amount)
        return f"{min_amount} - {max_amount} {company.currency_id.name}"

    def get_gift_frequency_label(self):
        if not self.gift_frequency:
            return _("Unlimited")
        if self.yearly_threshold:
            if self.gift_frequency == 1:
                return _("Once a year")
            return _("%s / year") % self.gift_frequency
        return _("%s total") % self.gift_frequency

    def get_gift_frequency_indicator(self):
        if not self.yearly_threshold and self.gift_frequency == 1:
            return "*"
        return ""
