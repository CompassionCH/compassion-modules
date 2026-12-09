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
class TestCommunicationSource(TransactionCase):
    """A communication is the source of what it brings: a mailing, unless it is
    made on an existing source, whose category stays."""

    def _config(self, **vals):
        return self.env["partner.communication.config"].create(
            {
                "model_id": self.env.ref("base.model_res_partner").id,
                "send_mode": "physical",
                **vals,
            }
        )

    def test_new_source_is_a_mailing(self):
        medium_obj = self.env["utm.medium"]
        email = medium_obj.search([("name", "=", "Email")], limit=1) or (
            medium_obj.create({"name": "Email"})
        )
        config = self._config(name="Communication source mailing")
        self.assertEqual(config.source_id.category, "mailing")
        self.assertEqual(config.source_id._guess_medium(), email)

    def test_existing_source_keeps_its_category(self):
        source = self.env["utm.source"].create(
            {"name": "Communication source event", "category": "event"}
        )
        config = self._config(source_id=source.id)
        self.assertEqual(config.source_id, source)
        self.assertEqual(source.category, "event")
