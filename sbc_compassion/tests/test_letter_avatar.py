from odoo import fields
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from odoo.addons.sponsorship_compassion.tests.test_child_pictures import (
    SponsorPictureCase,
    _image,
)


@tagged("post_install", "-at_install")
class TestLetterAvatar(SponsorPictureCase):
    def test_staff_letter_avatar(self):
        staff = new_test_user(
            self.env,
            login="picture_letter",
            groups="base.group_user,child_compassion.group_sponsorship",
        )
        letter = self.env["correspondence"].create(
            {
                "sponsorship_id": self.contract.id,
                "partner_id": self.payer.partner_id.id,
                "direction": "Beneficiary To Supporter",
                "status_date": fields.Datetime.now(),
            }
        )
        self.assertEqual(
            letter.with_user(staff).read(["avatar_128"])[0]["avatar_128"],
            _image("pink"),
        )
