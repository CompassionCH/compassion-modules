from odoo.tests import tagged

from odoo.addons.sponsorship_compassion.tests.test_child_pictures import (
    SponsorPictureCase,
)


@tagged("post_install", "-at_install")
class TestContractImage(SponsorPictureCase):
    def test_child_image(self):
        self._assert_contract_portrait("child_image")

    def test_accounting_child_image(self):
        self._assert_accounting_portrait("child_image")
