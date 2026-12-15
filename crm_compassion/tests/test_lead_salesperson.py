##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestLeadSalesperson(TransactionCase):
    """The Salesperson of the donor is responsible for their opportunities
    and is notified when someone else creates one."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salesperson = new_test_user(
            cls.env, "rel_manager", groups="sales_team.group_sale_salesman"
        )
        cls.creator = new_test_user(
            cls.env,
            "pledge_creator",
            groups="sales_team.group_sale_salesman_all_leads",
        )
        cls.own_documents_user = new_test_user(
            cls.env, "own_documents", groups="sales_team.group_sale_salesman"
        )
        cls.donor = cls.env["res.partner"].create(
            {"name": "Donor", "user_id": cls.salesperson.id}
        )

    def _assignment_notifications(self, lead):
        return self.env["mail.message"].search(
            [
                ("model", "=", "crm.lead"),
                ("res_id", "=", lead.id),
                ("message_type", "=", "user_notification"),
                ("partner_ids", "in", self.salesperson.partner_id.ids),
            ]
        )

    def test_created_by_someone_else_goes_to_the_salesperson(self):
        lead = (
            self.env["crm.lead"]
            .with_user(self.creator)
            .create(
                {"name": "Pledge", "type": "opportunity", "partner_id": self.donor.id}
            )
        )
        self.assertEqual(lead.user_id, self.salesperson)
        self.assertTrue(self._assignment_notifications(lead))

    def test_form_takes_the_salesperson(self):
        form = Form(self.env["crm.lead"].with_user(self.creator))
        form.name = "Pledge"
        form.partner_id = self.donor
        lead = form.save()
        self.assertEqual(lead.user_id, self.salesperson)
        self.assertTrue(self._assignment_notifications(lead))

    def test_given_responsible_is_kept(self):
        lead = self.env["crm.lead"].create(
            {"name": "Pledge", "partner_id": self.donor.id, "user_id": self.creator.id}
        )
        self.assertEqual(lead.user_id, self.creator)

    def test_partner_without_salesperson(self):
        donor = self.env["res.partner"].create({"name": "Other donor"})
        lead = (
            self.env["crm.lead"]
            .with_user(self.creator)
            .create({"name": "Pledge", "partner_id": donor.id})
        )
        self.assertEqual(lead.user_id, self.creator)

    def test_own_documents_user_keeps_the_opportunity(self):
        # They may not create an opportunity for someone else
        lead = (
            self.env["crm.lead"]
            .with_user(self.own_documents_user)
            .create({"name": "Pledge", "partner_id": self.donor.id})
        )
        self.assertEqual(lead.user_id, self.own_documents_user)

    def test_form_keeps_a_chosen_responsible(self):
        form = Form(self.env["crm.lead"].with_user(self.creator))
        form.name = "Pledge"
        form.user_id = self.own_documents_user
        form.partner_id = self.donor
        lead = form.save()
        self.assertEqual(lead.user_id, self.own_documents_user)
        self.assertFalse(self._assignment_notifications(lead))

    def test_form_keeps_the_responsible_of_the_context(self):
        form = Form(
            self.env["crm.lead"]
            .with_user(self.creator)
            .with_context(default_user_id=self.own_documents_user.id)
        )
        form.name = "Pledge"
        form.partner_id = self.donor
        lead = form.save()
        self.assertEqual(lead.user_id, self.own_documents_user)

    def test_form_keeps_the_responsible_of_an_existing_opportunity(self):
        lead = (
            self.env["crm.lead"]
            .with_user(self.creator)
            .create({"name": "Pledge", "user_id": self.creator.id})
        )
        with Form(lead.with_user(self.creator)) as form:
            form.partner_id = self.donor
        self.assertEqual(lead.user_id, self.creator)

    def test_form_changing_the_donor_changes_the_salesperson(self):
        other_salesperson = new_test_user(
            self.env, "other_rel_manager", groups="sales_team.group_sale_salesman"
        )
        other_donor = self.env["res.partner"].create(
            {"name": "Other donor", "user_id": other_salesperson.id}
        )
        form = Form(self.env["crm.lead"].with_user(self.creator))
        form.name = "Pledge"
        form.partner_id = self.donor
        self.assertEqual(form.user_id, self.salesperson)
        form.partner_id = other_donor
        lead = form.save()
        self.assertEqual(lead.user_id, other_salesperson)

    def test_form_changing_to_a_donor_without_salesperson(self):
        donor = self.env["res.partner"].create({"name": "Donor without manager"})
        form = Form(self.env["crm.lead"].with_user(self.creator))
        form.name = "Pledge"
        form.partner_id = self.donor
        form.partner_id = donor
        lead = form.save()
        self.assertEqual(lead.user_id, self.creator)

    def test_form_keeps_a_responsible_chosen_after_the_donor(self):
        other_donor = self.env["res.partner"].create(
            {"name": "Other donor", "user_id": self.creator.id}
        )
        form = Form(self.env["crm.lead"].with_user(self.creator))
        form.name = "Pledge"
        form.partner_id = self.donor
        form.user_id = self.own_documents_user
        form.partner_id = other_donor
        lead = form.save()
        self.assertEqual(lead.user_id, self.own_documents_user)

    def test_form_keeps_an_empty_responsible(self):
        donor = self.env["res.partner"].create({"name": "Donor without manager"})
        form = Form(self.env["crm.lead"].with_user(self.creator))
        form.name = "Pledge"
        form.user_id = self.env["res.users"]
        form.partner_id = donor
        lead = form.save()
        self.assertFalse(lead.user_id)
