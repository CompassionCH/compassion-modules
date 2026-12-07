##############################################################################
#
#    Copyright (C) 2025 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from io import BytesIO

from PyPDF2 import PdfFileReader, PdfFileWriter
from PyPDF2.errors import PdfReadError

from odoo.tests import BaseCase

from ..tools.pdf_repair import read_pdf, repair_pdf


def _make_pdf(nbr_pages=2):
    writer = PdfFileWriter()
    for _i in range(nbr_pages):
        writer.add_blank_page(100, 100)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def _break_xref(pdf_data):
    """Reproduce scanners writing an xref table starting at 1 instead of 0."""
    index = pdf_data.rindex(b"xref\n0 ")
    return pdf_data[:index] + b"xref\n1 " + pdf_data[index + len(b"xref\n0 ") :]


class TestPdfRepair(BaseCase):
    def test_malformed_pdf_is_unreadable_in_strict_mode(self):
        broken = _break_xref(_make_pdf())
        with self.assertRaises(PdfReadError):
            _ = PdfFileReader(BytesIO(broken)).numPages

    def test_read_pdf_is_tolerant(self):
        broken = _break_xref(_make_pdf(3))
        self.assertEqual(read_pdf(BytesIO(broken)).numPages, 3)

    def test_repair_malformed_pdf(self):
        repaired = repair_pdf(_break_xref(_make_pdf(2)))
        self.assertEqual(PdfFileReader(BytesIO(repaired)).numPages, 2)

    def test_valid_pdf_is_untouched(self):
        pdf_data = _make_pdf()
        self.assertEqual(repair_pdf(pdf_data), pdf_data)

    def test_unrepairable_data_is_returned_as_is(self):
        self.assertEqual(repair_pdf(b"not a pdf"), b"not a pdf")
