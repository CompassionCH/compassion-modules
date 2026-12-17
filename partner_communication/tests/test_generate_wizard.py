from unittest.mock import patch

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

    def test_rule_that_creates_one_communication_per_office(self):
        """A country module may split a communication between its offices."""
        partner = self.env["res.partner"].create({"name": "Recipient"})
        template = self.env["mail.template"].create(
            {
                "name": "Rule of two offices",
                "model_id": self.env.ref(
                    "partner_communication.model_partner_communication_job"
                ).id,
                "subject": "Hello",
                "body_html": "<p>Hello</p>",
            }
        )
        config = self.env["partner.communication.config"].create(
            {
                "name": "Rule of two offices",
                "model_id": self.env.ref("base.model_res_partner").id,
                "send_mode": "digital",
                "email_template_id": template.id,
                "forbid_merging": True,
            }
        )
        wizard = self.env["partner.communication.generate.wizard"].create(
            {"model_id": config.id}
        )
        vals = {
            "partner_id": partner.id,
            "object_ids": partner.id,
            "config_id": config.id,
        }
        job_class = self.registry["partner.communication.job"]
        jobs = self.env["partner.communication.job"].create([vals, vals])
        with patch.object(job_class, "create", return_value=jobs):
            created = wizard.create_communication(vals, {"force_language": "en_US"})
        self.assertEqual(created, jobs)
        wizard.invalidate_recordset()
        self.assertEqual(wizard.communication_ids, jobs)
