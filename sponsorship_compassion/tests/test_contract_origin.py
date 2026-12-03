import importlib.util

from odoo.tests import TransactionCase
from odoo.tools.misc import file_path


def load_migration(module, version):
    path = file_path(f"{module}/migrations/{version}/post-migration.py")
    spec = importlib.util.spec_from_file_location(f"{module}_{version}", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


class WonSponsorshipsCase(TransactionCase):
    """Fixtures for the won sponsorships counted on an origin."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Won sponsorships partner",
                "country_id": cls.env.ref("base.ch").id,
            }
        )
        payment_method = cls.env["account.payment.method"].create(
            {
                "name": "Won sponsorships method",
                "code": "won_sponsorships_test",
                "payment_type": "inbound",
                "bank_account_required": False,
            }
        )
        payment_mode = cls.env["account.payment.mode"].create(
            {
                "name": "Won sponsorships mode",
                "bank_account_link": "variable",
                "payment_method_id": payment_method.id,
            }
        )
        cls.group = cls.env["recurring.contract.group"].create(
            {
                "partner_id": cls.partner.id,
                "payment_mode_id": payment_mode.id,
                "advance_billing_months": 1,
                "recurring_value": 1,
                "recurring_unit": "month",
            }
        )
        cls.product = cls.env["product.product"].create({"name": "Won sponsorships"})
        cls.pricelist = cls.env["product.pricelist"].create(
            {"name": "Won sponsorships pricelist"}
        )

    def create_contract(self, origin):
        return self.env["recurring.contract"].create(
            {
                "partner_id": self.partner.id,
                "group_id": self.group.id,
                "origin_id": origin.id,
                "pricelist_id": self.pricelist.id,
                "activation_date": "2026-11-01",
                "contract_line_ids": [
                    (0, 0, {"product_id": self.product.id, "quantity": 1, "amount": 40})
                ],
            }
        )

    def set_stale_count(self, table, record):
        self.env.flush_all()
        self.env.cr.execute(
            f"UPDATE {table} SET won_sponsorships = 1, conversion_rate = 100"  # noqa: S608
            " WHERE id = %s",
            (record.id,),
        )
        self.env.invalidate_all()


class TestContractOrigin(WonSponsorshipsCase):
    def setUp(self):
        super().setUp()
        Origin = self.env["recurring.contract.origin"]
        self.origin = Origin.create({"type": "other", "other_name": "Won first"})
        self.other_origin = Origin.create({"type": "other", "other_name": "Won second"})
        self.contract = self.create_contract(self.origin)

    def test_moving_last_sponsorship_resets_count(self):
        self.assertEqual(self.origin.won_sponsorships, 1)
        self.assertEqual(self.origin.conversion_rate, 100.0)
        self.contract.origin_id = self.other_origin
        self.assertEqual(self.origin.won_sponsorships, 0)
        self.assertEqual(self.origin.conversion_rate, 0.0)
        self.assertEqual(self.other_origin.won_sponsorships, 1)
        self.assertEqual(self.other_origin.conversion_rate, 100.0)

    def test_deleting_last_sponsorship_resets_count(self):
        self.contract.unlink()
        self.assertEqual(self.origin.won_sponsorships, 0)
        self.assertEqual(self.origin.conversion_rate, 0.0)

    def test_migration_recounts_stale_origin(self):
        self.contract.origin_id = self.other_origin
        self.set_stale_count("recurring_contract_origin", self.origin)
        self.assertEqual(self.origin.won_sponsorships, 1)
        migration = load_migration("sponsorship_compassion", "18.0.1.0.3")
        migration._recount_won_sponsorships(self.env)
        self.assertEqual(self.origin.won_sponsorships, 0)
        self.assertEqual(self.origin.conversion_rate, 0.0)
        self.assertEqual(self.other_origin.won_sponsorships, 1)
