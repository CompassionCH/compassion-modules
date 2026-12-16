import base64
from io import BytesIO

from dateutil.relativedelta import relativedelta
from lxml import html
from PIL import Image

from odoo import fields
from odoo.tests import TransactionCase

from ..models.correspondence_text_box import PAGE_HEIGHT_PX


class TestCorrespondenceReport(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, no_upsert=True))
        sponsor = cls.env["res.partner"].create({"name": "Report Sponsor"})
        hold = cls.env["compassion.hold"].create(
            {
                "hold_id": "99999992",
                "type": "Consignment Hold",
                "expiration_date": fields.Datetime.now() + relativedelta(weeks=2),
                "primary_owner": cls.env.user.id,
            }
        )
        child = cls.env["compassion.child"].create(
            {
                "local_id": "TT123456789",
                "global_id": "99999991",
                "firstname": "Report",
                "preferred_name": "Report",
                "lastname": "Child",
                "state": "N",
                "birthdate": fields.Date.today() - relativedelta(years=8),
                "project_id": cls.env["compassion.project"]
                .create({"fcp_id": "TT123"})
                .id,
                "hold_id": hold.id,
            }
        )
        cls.sponsorship = cls.env["recurring.contract"].create(
            {
                "partner_id": sponsor.id,
                "correspondent_id": sponsor.id,
                "group_id": cls.env["recurring.contract.group"]
                .create({"partner_id": sponsor.id})
                .id,
                "child_id": child.id,
                "type": "S",
            }
        )
        text_box = cls.env["correspondence.text.box"].create(
            {
                "name": "Report box",
                "x_min": 10,
                "y_min": 20,
                "width": 80,
                "height": 60,
                "text_line_height": 24,
                "text_type": "Original",
            }
        )
        background = BytesIO()
        Image.new("RGB", (210, 297), "red").save(background, "JPEG")
        cls.template = cls.env["correspondence.template"].create(
            {
                "name": "Background on the front only",
                "page_ids": [
                    (
                        0,
                        0,
                        {
                            "page_index": 1,
                            "background": base64.b64encode(background.getvalue()),
                            "text_box_ids": [(6, 0, text_box.ids)],
                        },
                    ),
                    (0, 0, {"page_index": 2, "text_box_ids": [(6, 0, text_box.ids)]}),
                ],
            }
        )

    def _create_letter(self, texts):
        letter = self.env["correspondence"].create(
            {
                "sponsorship_id": self.sponsorship.id,
                "direction": "Supporter To Beneficiary",
                "template_id": self.template.id,
                "page_ids": [(0, 0, {}) for _text in texts],
            }
        )
        for page, text in zip(letter.page_ids, texts, strict=True):
            page.set_text("original_text", text)
        return letter

    def _render_sheets(self, letter):
        report = self.env["ir.actions.report"]._render_qweb_html(
            "sbc_compassion.report_correspondence", letter.ids
        )[0]
        return html.fromstring(report).xpath(
            "//div[contains(@class, 'image-container')]"
        )

    def _has_a4_height(self, sheets):
        a4_height = f"height: {PAGE_HEIGHT_PX - 2}px"
        return [a4_height in sheet.get("style", "") for sheet in sheets]

    def test_page_without_background_prints_its_text(self):
        """A page whose template has no background prints its text on an A4
        sheet; a page with no text to print gets no height."""
        letter = self._create_letter(
            ["Front text one", "Back text two", "Front text three", "\n \n"]
        )

        sheets = self._render_sheets(letter)

        self.assertEqual(len(sheets), 4)
        heights = self._has_a4_height(sheets)
        # Pages 2 and 4 use the template page without background: only page 2
        # has a text to print, page 4 only has blank lines.
        self.assertEqual(heights, [False, True, False, False])
        self.assertIn("Back text two", sheets[1].text_content())

    def test_page_without_background_and_no_printed_text(self):
        """The text of a page is not printed once GMC holds the image of the
        page: its sheet without background gets no height."""
        letter = self._create_letter(["Front text", "Back text"])
        for index, page in enumerate(letter.page_ids, 1):
            # The URL of a page is unique
            page.original_page_url = f"https://example.com/page{index}"
        # The flag is computed without dependencies: read it again
        letter.invalidate_recordset(["report_needs_original_text"])
        self.assertFalse(letter.report_needs_original_text)

        sheets = self._render_sheets(letter)

        self.assertEqual(self._has_a4_height(sheets), [False, False])
