##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class ThankYouCase(AccountTestInvoicingCommon):
    """Donations in a company with its own chart of accounts and journals."""

    @classmethod
    def get_default_groups(cls):
        """The base test classes create contacts and product categories, which
        some databases do not let accountants do."""
        return (
            super().get_default_groups()
            | cls.env.ref("base.group_partner_manager")
            | cls.env.ref("product.group_product_manager")
        )

    @classmethod
    def setUpClass(cls):
        """The letters are written by jobs, not by an accountant."""
        super().setUpClass()
        cls.env = cls.env(su=True)
