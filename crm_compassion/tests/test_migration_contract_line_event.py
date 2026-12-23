##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import importlib.util
from datetime import datetime, timedelta

from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_path


def _load_post_migration():
    path = file_path("crm_compassion/migrations/18.0.1.1.1/post-migration.py")
    spec = importlib.util.spec_from_file_location("crm_post_migration_18_0_1_1_1", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged("post_install", "-at_install")
class TestMigrationContractLineEvent(TransactionCase):
    """18.0.1.1.1 post-migration: the unpaid contract lines lose their event."""

    def test_only_unpaid_contract_lines_lose_event(self):
        now = datetime.now()
        event = self.env["crm.event.compassion"].create(
            {
                "name": "Migration test concert",
                "type": "concert",
                "start_date": now,
                "end_date": now + timedelta(days=1),
                "hold_start_date": now.date(),
                "user_id": self.env.uid,
            }
        )
        partner = self.env["res.partner"].create({"name": "Migration test donor"})
        product = self.env["product.product"].create(
            {"name": "Migration test donation", "type": "service"}
        )
        group = self.env["recurring.contract.group"].create({"partner_id": partner.id})
        contract = self.env["recurring.contract"].create(
            {
                "type": "O",
                "partner_id": partner.id,
                "group_id": group.id,
                "origin_id": event.origin_id.id,
                "contract_line_ids": [
                    (0, 0, {"product_id": product.id, "amount": 40.0})
                ],
            }
        )
        invoices = self.env["account.move"].create(
            [
                {
                    "move_type": "out_invoice",
                    "partner_id": partner.id,
                    "invoice_line_ids": [
                        (
                            0,
                            0,
                            {
                                "product_id": product.id,
                                "price_unit": 40,
                                "contract_id": line_contract.id,
                            },
                        )
                    ],
                }
                for line_contract in (contract, contract, contract, contract.browse())
            ]
        )
        unpaid, blocked, paid, donation = invoices.invoice_line_ids
        account = unpaid.account_id
        entry_line = (
            self.env["account.move"]
            .create(
                {
                    "move_type": "entry",
                    "line_ids": [
                        (
                            0,
                            0,
                            {
                                "account_id": account.id,
                                "credit": 40,
                                "contract_id": contract.id,
                            },
                        ),
                        (0, 0, {"account_id": account.id, "debit": 40}),
                    ],
                }
            )
            .line_ids.filtered("contract_id")
        )
        lines = invoices.invoice_line_ids | entry_line
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_move_line SET event_id = %s WHERE id IN %s",
            [event.id, tuple(lines.ids)],
        )
        for line, state in ((paid, "paid"), (blocked, "blocked")):
            self.env.cr.execute(
                "UPDATE account_move_line SET payment_state = %s WHERE id = %s",
                [state, line.id],
            )
        self.env.invalidate_all()

        _load_post_migration().migrate(self.env.cr, "18.0.1.1.0")

        self.env.invalidate_all()
        self.assertFalse(unpaid.event_id)
        self.assertFalse(blocked.event_id)
        self.assertEqual(entry_line.event_id, event)
        self.assertEqual(paid.event_id, event)
        self.assertEqual(donation.event_id, event)
