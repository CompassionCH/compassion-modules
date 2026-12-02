from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo import fields
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestGiftThresholdCurrency(TransactionCase):
    """A gift type has its official limits in USD; a rule in another currency
    replaces them for the gifts in that currency."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, no_upsert=True))
        cls.usd = cls.env.ref("base.USD")
        # an office of its own, never in USD whatever the database
        cls.company_currency = cls.env.ref("base.EUR")
        (cls.usd | cls.company_currency).active = True
        cls.company = cls.env["res.company"].create(
            {"name": "Threshold Office", "currency_id": cls.company_currency.id}
        )
        cls.env = cls.env(
            context=dict(
                cls.env.context,
                allowed_company_ids=[cls.company.id, cls.env.company.id],
            )
        )
        cls.other_currency = cls.env["res.currency"].search(
            [("id", "not in", (cls.usd | cls.company_currency).ids)], limit=1
        )
        cls.Threshold = cls.env["gift.threshold.settings"]
        cls.Threshold.search([]).unlink()
        types = cls.env["sponsorship.gift.type"].search([], limit=2)
        cls.gift_type, cls.other_type = types[0], types[1]
        cls.official = cls.Threshold.create(
            {
                "gift_type_id": cls.gift_type.id,
                "currency_id": cls.usd.id,
                "min_amount": 10,
                "max_amount": 100,
                "gift_frequency": 2,
                "yearly_threshold": True,
            }
        )
        cls.other_official = cls.Threshold.create(
            {"gift_type_id": cls.other_type.id, "min_amount": 1, "max_amount": 50}
        )
        cls.sponsorship = cls._sponsorship()

    @classmethod
    def _sponsorship(cls):
        """An active sponsorship of the office."""
        partner = cls.env["res.partner"].create(
            {
                "name": "Threshold Sponsor",
                "country_id": (cls.env.company.country_id or cls.env.ref("base.ch")).id,
            }
        )
        project = cls.env["compassion.project"].create(
            {"fcp_id": "threshold_fcp", "last_update_date": fields.Date.today()}
        )
        child = cls.env["compassion.child"].create(
            {
                "name": "Threshold Child",
                "global_id": "threshold_child",
                "local_id": "TC1234567",
                "project_id": project.id,
            }
        )
        group = cls.env["recurring.contract.group"].create(
            {"partner_id": partner.id, "company_id": cls.company.id}
        )
        # the hold of the child (a GMC exchange) is out of scope here
        with patch.object(
            cls.registry["compassion.child"],
            "child_sponsored",
            lambda child, sponsor_id: None,
        ):
            sponsorship = cls.env["recurring.contract"].create(
                {
                    "type": "S",
                    "child_id": child.id,
                    "partner_id": partner.id,
                    "correspondent_id": partner.id,
                    "group_id": group.id,
                    "company_id": cls.company.id,
                }
            )
        sponsorship.activation_date = fields.Date.today()
        return sponsorship

    def _local_rule(self, **values):
        return self.Threshold.create(
            {
                "gift_type_id": self.gift_type.id,
                "currency_id": self.company_currency.id,
                "min_amount": 200,
                "max_amount": 1200,
                "gift_frequency": 1,
                "yearly_threshold": True,
                **values,
            }
        )

    def _gift(self, amount, state="draft"):
        gift = self.env["sponsorship.gift"].create(
            {
                "sponsorship_id": self.sponsorship.id,
                "gift_type_id": self.gift_type.id,
                "amount": amount,
                "gift_date": fields.Date.today(),
            }
        )
        gift.state = state
        return gift

    def _check(self, amount):
        """Eligibility of a new gift, then set aside (a pending gift of the
        same sponsorship would take the next one in)."""
        gift = self._gift(amount)
        result = gift.is_eligible()
        gift.state = "Undeliverable"
        return result

    def _in_usd(self, amount):
        return self.company_currency._convert(
            amount, self.usd, self.company, fields.Date.today(), round=False
        )

    def test_rule_in_the_currency_replaces_the_official_one(self):
        local = self._local_rule()
        self.assertEqual(
            self.Threshold._get_rule(self.gift_type, self.company_currency), local
        )
        self.assertEqual(
            self.Threshold._get_rule(self.gift_type, self.other_currency),
            self.official,
        )
        # only for its gift type
        self.assertEqual(
            self.Threshold._get_rule(self.other_type, self.company_currency),
            self.other_official,
        )

    def test_rules_one_per_gift_type(self):
        local = self._local_rule()
        self.assertEqual(
            self.Threshold._get_rules(self.company_currency),
            local | self.other_official,
        )
        self.assertEqual(
            self.Threshold._get_rules(self.other_currency),
            self.official | self.other_official,
        )

    def test_without_official_rule_the_first_one_applies(self):
        local = self._local_rule()
        self.official.unlink()
        self.assertEqual(
            self.Threshold._get_rule(self.gift_type, self.other_currency), local
        )

    def test_official_rule_is_in_usd_by_default(self):
        self.assertEqual(self.other_official.currency_id, self.usd)

    def test_one_rule_per_gift_type_and_currency(self):
        self._local_rule()
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError):
            self._local_rule(min_amount=1)
            self.env.flush_all()

    def test_gift_checked_against_the_rule_of_its_currency(self):
        self._local_rule(yearly_threshold=False, gift_frequency=0)
        self.assertFalse(self._check(199)[0])
        eligible, message = self._check(1201)
        self.assertFalse(eligible)
        self.assertIn(f"1200.00 {self.company_currency.name}", message)
        self.assertEqual(self._check(1200), (True, ""))

    def test_gift_checked_against_the_official_rule_converted(self):
        amount = self.usd._convert(
            101, self.company_currency, self.company, fields.Date.today()
        )
        eligible, message = self._gift(amount).is_eligible()
        self.assertFalse(eligible)
        self.assertIn("USD", message)
        self.assertAlmostEqual(self._in_usd(amount), 101, delta=0.01)

    def test_yearly_limit_adds_the_other_gifts_in_the_rule_currency(self):
        """Frequency 1: one gift of the maximum, a second one is refused; the
        gift checked is counted once."""
        self._local_rule()
        first = self._gift(1200)
        self.assertEqual(first.is_eligible(), (True, ""))
        first.state = "Delivered"
        eligible, message = self._gift(200).is_eligible()
        self.assertFalse(eligible)
        self.assertIn("Yearly threshold", message)

    def test_yearly_limit_allows_the_frequency(self):
        """Official rule: 2 gifts of (nearly) the maximum a year."""
        amount = self.usd._convert(
            99, self.company_currency, self.company, fields.Date.today()
        )
        first = self._gift(amount)
        first.state = "Delivered"
        eligible, message = self._gift(amount).is_eligible()
        self.assertTrue(eligible, message)
