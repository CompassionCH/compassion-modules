import base64
from datetime import date
from io import BytesIO
from unittest.mock import patch
from urllib.parse import urlencode

from PIL import Image

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, tagged
from odoo.tests.common import new_test_user
from odoo.tools.image import image_process


def _image(color):
    stream = BytesIO()
    Image.new("RGB", (8, 8), color).save(stream, "PNG")
    return base64.b64encode(stream.getvalue())


class SponsorPictureCase(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.payer, cls.writer, cls.other = (
            new_test_user(cls.env, login=login, groups="base.group_portal")
            for login in ("picture_payer", "picture_writer", "picture_other")
        )
        for user in (cls.payer, cls.writer, cls.other):
            user.partner_id.country_id = cls.env.ref("base.ch")
        cls.product = cls.env["product.product"].create(
            {"name": "Picture sponsorship", "type": "service"}
        )
        cls.pricelist = cls.env["product.pricelist"].create({"name": "Pictures"})
        cls.project = cls.env["compassion.project"].create(
            {"fcp_id": "PIC01", "last_update_date": date(2024, 1, 1)}
        )
        cls.own = cls._picture("PIC010001", "red")
        cls.foreign = cls._picture("PIC010002", "green")
        cls.available = cls._picture("PIC010003", "blue")
        cls.contract = cls._sponsor(cls.own.child_id, cls.payer, cls.writer)
        cls.other_contract = cls._sponsor(cls.foreign.child_id, cls.other, cls.other)

    @classmethod
    def _picture(cls, code, color, child=None, taken=date(2024, 1, 1)):
        child = child or cls.env["compassion.child"].create(
            {
                "name": code,
                "global_id": code,
                "local_id": code,
                "project_id": cls.project.id,
                "birthdate": date(2015, 1, 1),
                "state": "N",
            }
        )
        pictures = cls.env["compassion.child.pictures"]
        headshot = {"red": "pink", "green": "lime", "blue": "cyan"}[color]
        with patch.object(
            type(pictures), "_fetch_and_attach_pictures", return_value=taken
        ):
            return pictures.create(
                {
                    "child_id": child.id,
                    "image_url": f"https://example.org/{code}.png",
                    "fullshot": _image(color),
                    "headshot": _image(headshot),
                }
            )

    @classmethod
    def _sponsor(cls, child, payer, writer):
        group = cls.env["recurring.contract.group"].create(
            {"partner_id": payer.partner_id.id}
        )
        return cls.env["recurring.contract"].create(
            {
                "type": "S",
                "state": "active",
                "child_id": child.id,
                "partner_id": payer.partner_id.id,
                "correspondent_id": writer.partner_id.id,
                "group_id": group.id,
                "pricelist_id": cls.pricelist.id,
                "contract_line_ids": [
                    Command.create({"product_id": cls.product.id, "amount": 40})
                ],
            }
        )

    def _download(self, record, field):
        params = urlencode(
            {
                "model": record._name,
                "id": record.id,
                "field": field,
                "download": "true",
            },
        )
        return self.url_open(f"/web/image?{params}")

    def _allow_profile_read(self, model, group):
        # Standalone installations have no website profile permissions.
        user = (
            self.payer
            if group == "base.group_portal"
            else self.env.ref("base.public_user")
        )
        if not self.env[model].with_user(user).has_access("read"):
            self.env["ir.model.access"].create(
                {
                    "name": "View profile",
                    "group_id": self.env.ref(group).id,
                    "model_id": self.env["ir.model"]._get_id(model),
                    "perm_read": True,
                }
            )

    def _assert_contract_portrait(self, field):
        self._allow_profile_read("compassion.child", "base.group_portal")
        self._allow_profile_read("recurring.contract", "base.group_portal")
        self.authenticate(self.payer.login, self.payer.login)
        response = self._download(self.contract, field)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, base64.b64decode(_image("pink")))
        self.contract.state = "cancelled"
        self.assertNotEqual(
            self._download(self.contract, field).content, response.content
        )

    def _assert_accounting_portrait(self, field):
        accountant = new_test_user(
            self.env, login="picture_invoice", groups="account.group_account_invoice"
        )
        self.assertFalse(accountant.has_group("child_compassion.group_sponsorship"))
        self.assertFalse(self.own.child_id.with_user(accountant).has_access("read"))
        self.assertEqual(
            self.contract.with_user(accountant).read([field])[0][field], _image("pink")
        )


@tagged("post_install", "-at_install")
class TestSponsorPictures(SponsorPictureCase):
    def test_contract_avatar(self):
        self._assert_contract_portrait("avatar_128")

    def test_accounting_avatar(self):
        self._assert_accounting_portrait("avatar_128")

    def test_search_by_payer_and_correspondent(self):
        domain = [("id", "in", (self.own | self.foreign | self.available).ids)]
        for user, expected in (
            (self.payer, self.own),
            (self.writer, self.own),
            (self.other, self.foreign),
        ):
            with self.subTest(user=user.login):
                self.assertEqual(self.own.with_user(user).search(domain), expected)

    def test_read_and_browse(self):
        pictures = self.env["compassion.child.pictures"].with_user(self.writer)
        self.assertEqual(
            pictures.browse(self.own.id).read(["fullshot"])[0]["fullshot"],
            _image("red"),
        )
        for picture in (self.foreign, self.available):
            with self.subTest(picture=picture.id):
                record = pictures.browse(picture.id)
                with self.assertRaises(AccessError):
                    record.read(["fullshot"])
                with self.assertRaises(AccessError):
                    _ = record.headshot

    def test_staff_can_read_all_pictures(self):
        staff = new_test_user(
            self.env,
            login="picture_staff",
            groups="base.group_user,child_compassion.group_sponsorship",
        )
        self.assertEqual(
            self.available.child_id.with_user(staff).portrait, _image("cyan")
        )
        pictures = self.own | self.foreign | self.available
        self.assertEqual(
            pictures.with_user(staff).search([("id", "in", pictures.ids)], order="id"),
            pictures,
        )

    def test_picture_download(self):
        self.assertEqual(self._download(self.own, "fullshot").status_code, 404)
        self.authenticate(self.payer.login, self.payer.login)
        response = self._download(self.own, "fullshot")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, base64.b64decode(_image("red")))
        self.assertEqual(self._download(self.foreign, "fullshot").status_code, 404)
        self.assertEqual(self._download(self.available, "headshot").status_code, 404)

    def test_picture_attachments_are_private(self):
        attachments = self.env["ir.attachment"].search(
            [
                ("res_model", "=", self.foreign._name),
                ("res_id", "=", self.foreign.id),
                ("res_field", "in", ["headshot", "fullshot"]),
            ]
        )
        self.assertEqual(len(attachments), 2)
        self.authenticate(self.payer.login, self.payer.login)
        for attachment in attachments:
            self.assertFalse(attachment.public)
            self.assertFalse(attachment.access_token)
            self.assertEqual(self._download(attachment, "raw").status_code, 404)

    def test_former_sponsor_sees_complete_history(self):
        self.contract.write({"state": "terminated", "end_date": "2024-01-01 10:00:00"})
        later = self._picture("PIC010004", "green", self.own.child_id, date(2024, 1, 2))
        self.assertEqual(
            self.own.with_user(self.payer).search(
                [("child_id", "=", self.own.child_id.id)]
            ),
            later | self.own,
        )
        self.authenticate(self.writer.login, self.writer.login)
        self.assertEqual(self._download(self.own, "fullshot").status_code, 200)
        self.assertEqual(
            self._download(later, "fullshot").content, base64.b64decode(_image("green"))
        )

    def test_access_follows_sponsorship(self):
        picture = self.own.with_user(self.writer)
        self.assertTrue(picture.has_access("read"))
        self.contract.write({"state": "cancelled"})
        self.assertFalse(picture.has_access("read"))

    def test_only_visible_sponsorships(self):
        for values in (
            {"state": "draft", "parent_id": self.other_contract.id},
            {"state": "cancelled"},
            {"state": "active", "type": "O"},
        ):
            with self.subTest(values=values):
                self.contract.write(values)
                self.assertFalse(self.own.with_user(self.payer).has_access("read"))

    def test_sponsorship_types(self):
        for kind in ("SC", "SWP"):
            with self.subTest(kind=kind):
                self.contract.type = kind
                self.assertTrue(self.own.with_user(self.writer).has_access("read"))

    def test_unpublished_child_images(self):
        self._allow_profile_read("compassion.child", "base.group_public")
        self._allow_profile_read("compassion.child", "base.group_portal")
        for login in (None, self.payer.login):
            self.authenticate(login, login)
            for field in ("portrait", "fullshot", "avatar_128"):
                with self.subTest(login=login, field=field):
                    response = self._download(self.available.child_id, field)
                    if login:
                        self.assertEqual(response.status_code, 200)
                        placeholder = self.env["ir.binary"]._placeholder()
                        if field == "avatar_128":
                            placeholder = image_process(placeholder, size=(128, 128))
                        self.assertEqual(response.content, placeholder)
                    else:
                        self.assertEqual(response.status_code, 404)

    def test_pending_child_portrait(self):
        self._allow_profile_read("compassion.child", "base.group_portal")
        self.contract.state = "draft"
        self.own.child_id.state = "P"
        self.authenticate(self.payer.login, self.payer.login)
        self.assertEqual(
            self._download(self.own.child_id, "portrait").content,
            base64.b64decode(_image("pink")),
        )

    def test_roles_and_state_belong_to_one_contract(self):
        self.contract.state = "cancelled"
        self._sponsor(self.own.child_id, self.other, self.other)
        picture = self.own.with_user(self.payer)
        self.assertFalse(picture.has_access("read"))
        self.assertFalse(picture.search([("id", "=", picture.id)]))

    def test_contract_requires_lines(self):
        self.contract.contract_line_ids.unlink()
        self.assertFalse(self.own.with_user(self.payer).has_access("read"))

    def test_other_company(self):
        company = self.env["res.company"].create({"name": "Other company"})
        self.contract.group_id.company_id = company
        picture = self.own.with_user(self.payer)
        self.assertFalse(picture.has_access("read"))
        self.assertFalse(picture.search([("id", "=", picture.id)]))


@tagged("post_install", "-at_install")
class TestSponsorshipDetails(SponsorPictureCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Reproduce the portal grants on standalone installations.
        for model in (
            "recurring.contract",
            "recurring.contract.group",
            "recurring.contract.line",
        ):
            if not cls.env[model].with_user(cls.payer).has_access("write"):
                cls.env["ir.model.access"].create(
                    {
                        "name": "Manage contracts",
                        "group_id": cls.env.ref("base.group_portal").id,
                        "model_id": cls.env["ir.model"]._get_id(model),
                        "perm_read": True,
                        "perm_write": True,
                        "perm_create": model == "recurring.contract.line",
                        "perm_unlink": model == "recurring.contract.line",
                    }
                )

    def test_contract_details_are_managed_by_staff(self):
        contract = self.contract.with_user(self.payer)
        for field, value in {
            "type": "O",
            "child_id": self.foreign.child_id.id,
            "partner_id": self.other.partner_id.id,
            "correspondent_id": self.other.partner_id.id,
            "state": "terminated",
            "start_date": "2024-01-01",
            "end_date": "2024-02-01",
            "parent_id": self.other_contract.id,
            "company_id": self.env.company.id,
            "group_id": self.other_contract.group_id.id,
            "contract_line_ids": [Command.clear()],
        }.items():
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(AccessError, "sponsorship details"),
            ):
                contract.write({field: value})
        contract.sudo().write({"state": "waiting"})
        self.assertTrue(self.own.with_user(self.payer).has_access("read"))

    def test_contract_workflow_and_group(self):
        self.contract.state = "cancelled"
        contract = self.contract.with_user(self.payer)
        group = self.contract.group_id.with_user(self.payer)
        with self.assertRaisesRegex(AccessError, "sponsorship details"):
            contract.action_cancel_draft()
        with self.assertRaisesRegex(AccessError, "sponsorship details"):
            group.write(
                {"contract_ids": [Command.update(contract.id, {"state": "draft"})]}
            )
        with self.assertRaisesRegex(AccessError, "sponsorship details"):
            group.write({"company_id": self.env.company.id})

    def test_contract_group_membership(self):
        group = self.env["recurring.contract.group"].create(
            {"partner_id": self.payer.partner_id.id}
        )
        with self.assertRaisesRegex(AccessError, "sponsorship details"):
            group.with_user(self.payer).write(
                {"contract_ids": [Command.link(self.contract.id)]}
            )

    def test_contract_line_membership(self):
        line = self.contract.contract_line_ids.with_user(self.payer)
        with self.assertRaisesRegex(AccessError, "sponsorship details"):
            line.create(
                {
                    "contract_id": self.contract.id,
                    "product_id": self.product.id,
                    "amount": 40,
                }
            )
        with self.assertRaisesRegex(AccessError, "sponsorship details"):
            line.write({"contract_id": self.other_contract.id})
        with self.assertRaisesRegex(AccessError, "sponsorship details"):
            line.unlink()
