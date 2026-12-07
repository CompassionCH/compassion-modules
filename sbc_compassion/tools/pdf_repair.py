##############################################################################
#
#    Copyright (C) 2025 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
"""
Helpers to read scanned PDFs that are slightly malformed.

Some scanners write a cross-reference table starting at object 1 instead of 0
("xref / 1 13"). Poppler reads such files, but PyPDF2 in strict mode raises
"xref table not zero-indexed".
"""

import logging
from io import BytesIO

from PyPDF2 import PdfFileReader, PdfFileWriter

_logger = logging.getLogger(__name__)


def read_pdf(source):
    """PdfFileReader tolerant to minor structure defects.
    :param source: file-like object or path
    """
    return PdfFileReader(source, strict=False)


def repair_pdf(pdf_data):
    """
    Returns a clean version of the PDF. A readable PDF is returned untouched.
    The pages are copied as they are (images are not re-encoded).
    If it cannot be repaired, the original data is returned.
    :param pdf_data: bytes of the PDF
    :return: bytes
    """
    try:
        _ = PdfFileReader(BytesIO(pdf_data)).numPages
        return pdf_data
    except Exception:
        _logger.info("PDF is malformed, trying to repair it")
    try:
        reader = read_pdf(BytesIO(pdf_data))
        writer = PdfFileWriter()
        for page in reader.pages:
            writer.add_page(page)
        output = BytesIO()
        writer.write(output)
        repaired = output.getvalue()
        _ = PdfFileReader(BytesIO(repaired)).numPages
        return repaired
    except Exception:
        _logger.warning("Could not repair PDF", exc_info=True)
        return pdf_data
