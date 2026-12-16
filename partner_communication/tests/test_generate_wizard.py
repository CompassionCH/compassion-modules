from odoo.tests.common import TransactionCase


class TestGenerateWizard(TransactionCase):
    def test_rule_that_creates_nothing(self):
        """An inactive rule creates no communication: the wizard goes on with the
        next recipient, also when it renders in a chosen language."""
        config = self.env["partner.communication.config"].create(
            {
                "name": "Inactive rule",
                "model_id": self.env.ref("base.model_res_partner").id,
                "send_mode": "digital",
                "active": False,
            }
        )
        partner = self.env["res.partner"].create({"name": "Recipient"})
        wizard = self.env["partner.communication.generate.wizard"].create(
            {"model_id": config.id}
        )
        for options in ({}, {"force_language": "en_US"}):
            communication = wizard.create_communication(
                {
                    "partner_id": partner.id,
                    "object_ids": partner.id,
                    "config_id": config.id,
                },
                options,
            )
            self.assertFalse(communication)
        self.assertFalse(wizard.communication_ids)
