import base64
from unittest.mock import patch

from odoo.tests.common import TransactionCase


class TestCommunicationAttachments(TransactionCase):
    """The attachments of a communication follow its config (T3786)."""

    def test_config_change_regenerates_attachments(self):
        """Changing the config of a communication then refreshing its text
        attaches the documents of the new config: a sponsorship reminder
        switched from level 3, without payment slip, to level 1 gets its
        slip."""
        job_model = self.env["partner.communication.job"]
        # No e-mail template: the attachments are what is tested
        no_slip_config = self.env.ref(
            "partner_communication.default_communication"
        ).copy({"email_template_id": False})
        slip_config = no_slip_config.copy()
        partner = self.env["res.partner"].create({"name": "T3786 sponsor"})
        job = job_model.create(
            {
                "partner_id": partner.id,
                "config_id": no_slip_config.id,
                "send_mode": "physical",
            }
        )
        self.assertFalse(job.attachment_ids)
        slip = {
            "slip.pdf": [
                "partner_communication.a4_communication",
                base64.b64encode(b"%PDF-1.4"),
            ]
        }
        with patch.object(
            type(job_model), "_test_get_slip", create=True, return_value=slip
        ):
            slip_config.attachments_function = "_test_get_slip"
            job.config_id = slip_config
            job.refresh_text()
        self.assertEqual(job.state, "pending")
        self.assertEqual(job.attachment_ids.mapped("name"), ["slip.pdf"])
