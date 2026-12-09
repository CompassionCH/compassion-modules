##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestOriginCampaign(TransactionCase):
    """A sponsorship takes the campaign of its origin, unless it has its own."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env["res.partner"].create(
            {"name": "Origin campaign sponsor", "country_id": cls.env.ref("base.ch").id}
        )
        cls.product = cls.env["product.product"].create(
            {"name": "Origin campaign donation", "type": "service", "list_price": 40}
        )
        cls.pricelist = cls.env["product.pricelist"].create(
            {"name": "Origin campaign pricelist"}
        )
        cls.group = cls.env["recurring.contract.group"].create(
            {
                "partner_id": cls.partner.id,
                "advance_billing_months": 1,
                "recurring_value": 1,
                "recurring_unit": "month",
            }
        )
        campaign_obj = cls.env["utm.campaign"]
        cls.magazine = campaign_obj.create({"title": "Origin campaign magazine"})
        cls.newspaper = campaign_obj.create({"title": "Origin campaign newspaper"})
        cls.own = campaign_obj.create({"title": "Origin campaign own"})
        cls.unknown = cls.env.ref("sponsorship_compassion.utm_source_unknown")
        origin_obj = cls.env["recurring.contract.origin"]
        cls.origin_magazine = origin_obj.create(
            {
                "type": "other",
                "other_name": "Origin campaign A",
                "campaign_id": cls.magazine.id,
            }
        )
        cls.origin_newspaper = origin_obj.create(
            {
                "type": "other",
                "other_name": "Origin campaign B",
                "campaign_id": cls.newspaper.id,
            }
        )
        cls.origin_none = origin_obj.create(
            {"type": "other", "other_name": "Origin campaign C"}
        )

    def _contract(self, **vals):
        return self.env["recurring.contract"].create(
            {
                "type": "O",
                "partner_id": self.partner.id,
                "group_id": self.group.id,
                "pricelist_id": self.pricelist.id,
                "contract_line_ids": [
                    (0, 0, {"product_id": self.product.id, "amount": 40.0})
                ],
                **vals,
            }
        )

    def test_create_takes_origin_campaign(self):
        contract = self._contract(origin_id=self.origin_magazine.id)
        self.assertEqual(contract.campaign_id, self.magazine)

    def test_create_keeps_utm_defaults(self):
        """The defaults (context, website cookies) win over the origin and the
        Unknown source."""
        source = self.env["utm.source"].create({"name": "Origin campaign cookie"})
        contract = (
            self.env["recurring.contract"]
            .with_context(default_source_id=source.id, default_campaign_id=self.own.id)
            .create(
                {
                    "type": "O",
                    "partner_id": self.partner.id,
                    "group_id": self.group.id,
                    "pricelist_id": self.pricelist.id,
                    "origin_id": self.origin_magazine.id,
                }
            )
        )
        self.assertEqual(contract.source_id, source)
        self.assertEqual(contract.campaign_id, self.own)

    def test_onchange_of_origin_replaces_previous_origin_values(self):
        contract = self.env["recurring.contract"].new({"type": "O"})
        contract.origin_id = self.origin_magazine
        contract._onchange_origin_id_utm()
        self.assertEqual(contract.campaign_id, self.magazine)
        contract.origin_id = self.origin_newspaper
        contract._onchange_origin_id_utm()
        self.assertEqual(contract.campaign_id, self.newspaper)
        # a campaign chosen apart is kept
        contract.campaign_id = self.own
        contract.origin_id = self.origin_magazine
        contract._onchange_origin_id_utm()
        self.assertEqual(contract.campaign_id, self.own)

    def test_onchange_to_origin_without_campaign(self):
        """An origin without campaign or source clears the ones of the origin
        selected before (Unknown source), as a change of origin on a saved
        sponsorship does."""
        source = self.env["utm.source"].create({"name": "Origin campaign flyer"})
        self.origin_magazine.source_id = source
        contract = self.env["recurring.contract"].new({"type": "O"})
        contract.origin_id = self.origin_magazine
        contract._onchange_origin_id_utm()
        self.assertEqual(contract.campaign_id, self.magazine)
        self.assertEqual(contract.source_id, source)
        contract.origin_id = self.origin_none
        contract._onchange_origin_id_utm()
        self.assertFalse(contract.campaign_id)
        self.assertEqual(contract.source_id, self.unknown)
        # a campaign chosen apart is kept
        contract.campaign_id = self.own
        contract.origin_id = self.origin_magazine
        contract._onchange_origin_id_utm()
        contract.origin_id = self.origin_none
        contract._onchange_origin_id_utm()
        self.assertEqual(contract.campaign_id, self.own)

    def test_create_keeps_own_campaign(self):
        contract = self._contract(
            origin_id=self.origin_magazine.id, campaign_id=self.own.id
        )
        self.assertEqual(contract.campaign_id, self.own)

    def test_change_of_origin(self):
        follower = self._contract(origin_id=self.origin_magazine.id)
        without = self._contract()
        own = self._contract(origin_id=self.origin_magazine.id, campaign_id=self.own.id)
        (follower | without | own).write({"origin_id": self.origin_newspaper.id})
        self.assertEqual(follower.campaign_id, self.newspaper)
        self.assertEqual(without.campaign_id, self.newspaper)
        self.assertEqual(own.campaign_id, self.own)
        # The campaign of the previous origin doesn't stay on the sponsorship
        follower.origin_id = self.origin_none
        self.assertFalse(follower.campaign_id)

    def test_change_of_origin_campaign(self):
        follower = self._contract(origin_id=self.origin_none.id)
        own = self._contract(origin_id=self.origin_none.id, campaign_id=self.own.id)
        self.origin_none.campaign_id = self.magazine
        self.assertEqual(follower.campaign_id, self.magazine)
        self.assertEqual(own.campaign_id, self.own)
        self.origin_none.campaign_id = self.newspaper
        self.assertEqual(follower.campaign_id, self.newspaper)
        self.assertEqual(own.campaign_id, self.own)

    def test_source_follows_origin(self):
        magazine = self.env["utm.source"].create({"name": "Origin campaign magazine"})
        own = self.env["utm.source"].create({"name": "Origin campaign own"})
        follower = self._contract(origin_id=self.origin_none.id)
        kept = self._contract(origin_id=self.origin_none.id, source_id=own.id)
        self.origin_none.source_id = magazine
        self.assertEqual(follower.source_id, magazine)
        self.assertEqual(kept.source_id, own)
        follower.origin_id = self.origin_magazine
        self.assertEqual(follower.source_id, self.unknown)
        self.assertEqual(follower.campaign_id, self.magazine)

    def test_unknown_source(self):
        contract = self._contract(origin_id=self.origin_none.id)
        self.assertEqual(contract.source_id, self.unknown)
        # An unknown source follows the origin as an empty one
        magazine = self.env["utm.source"].create({"name": "Origin campaign print"})
        self.origin_none.source_id = magazine
        self.assertEqual(contract.source_id, magazine)

    def test_medium_guessed_from_source(self):
        medium_obj = self.env["utm.medium"]
        event = medium_obj.search([("name", "=", "Event")]) or medium_obj.create(
            {"name": "Event"}
        )
        other = medium_obj.search([("name", "=", "Other")]) or medium_obj.create(
            {"name": "Other"}
        )
        concert = self.env["utm.source"].create(
            {"name": "Origin campaign concert", "category": "event"}
        )
        self.assertEqual(self._contract(source_id=concert.id).medium_id, event)
        self.assertEqual(self._contract().medium_id, other)
        website = self.env.ref("utm.utm_medium_website")
        contract = self._contract(source_id=concert.id, medium_id=website.id)
        self.assertEqual(contract.medium_id, website)

    def test_track_expenses(self):
        plan = self.env["account.analytic.plan"].create(
            {"name": "Origin campaign costs"}
        )
        self.env["ir.config_parameter"].sudo().set_param(
            "sponsorship_compassion.cost_analytic_plan_id", str(plan.id)
        )
        action = self.magazine.action_track_expenses()
        account = self.magazine.cost_account_ids
        self.assertEqual(action["res_id"], account.id)
        self.assertEqual(account.plan_id, plan)
        # Opening it again gives the same account
        self.magazine.action_track_expenses()
        self.assertEqual(self.magazine.cost_account_ids, account)
        edition = self.env["utm.source"].create({"name": "Origin campaign edition"})
        edition.action_track_expenses()
        self.assertEqual(edition.cost_account_ids.source_id, edition)
