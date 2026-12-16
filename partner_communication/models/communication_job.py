##############################################################################
#
#    Copyright (C) 2016-2022 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino <ecino@compassion.ch>
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import base64
import logging
import re
import time
import unicodedata
from collections import defaultdict
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import urlparse

from odoo import Command, _, api, fields, models, tools
from odoo.exceptions import UserError
from odoo.tools import html2plaintext

from odoo.addons.base.models.ir_qweb import QWebException

_logger = logging.getLogger(__name__)
testing = tools.config.get("test_enable")

try:
    from PyPDF2 import PdfFileReader
except ImportError:
    _logger.warning(
        "Please install PyPDF2 for generating print versions of communications."
    )

try:
    from bs4 import BeautifulSoup
except ImportError:
    _logger.warning("Please install bs4 for using the module")


# GSM 03.38 basic charset. The extension table is left out, because its
# characters are not supported by all providers and Odoo counts them as unicode.
GSM7_CHARSET = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
GSM7_REPLACEMENTS = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "′": "'",
        "`": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "‟": '"',
        "″": '"',
        "«": '"',
        "»": '"',
        "‹": "'",
        "›": "'",
        "‐": "-",
        "‑": "-",
        "‒": "-",
        "–": "-",
        "—": "-",
        "―": "-",
        "•": "-",
        "…": "...",
        "|": "-",
        "~": "-",
        "[": "(",
        "]": ")",
        "{": "(",
        "}": ")",
        "\\": "/",
        "€": "EUR",
        "\t": " ",
        "\u00a0": " ",
        "\u2009": " ",
        "\u202f": " ",
    }
)


def sanitize_gsm7(text):
    """Keep only GSM-7 characters in the text, to avoid UCS-2 SMS encoding.
    Typographic characters are replaced by their plain equivalent, accented
    letters by their base letter and other characters are removed."""
    result = []
    for char in text.translate(GSM7_REPLACEMENTS):
        if char not in GSM7_CHARSET:
            char = "".join(
                c for c in unicodedata.normalize("NFKD", char) if c in GSM7_CHARSET
            )
        result.append(char)
    return "".join(result)


class MLStripper(HTMLParser):
    """Used to remove HTML tags."""

    def __init__(self):
        super().__init__()
        self.reset()
        self.fed = []

    def handle_data(self, d):
        self.fed.append(d)

    def get_data(self):
        return "".join(self.fed)


def strip_tags(html):
    s = MLStripper()
    s.feed(html)
    return s.get_data()


_JOB_CHANNEL = "root.partner_communication"


_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "source", "track", "wbr",
}  # fmt: skip


class _HtmlElements(HTMLParser):
    """Read where each element of an HTML text starts and ends in it, and its
    text, without changing the HTML."""

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.source = source
        # getpos() counts the lines at "\n" only
        self.line_starts = [0] + [
            index + 1 for index, char in enumerate(source) if char == "\n"
        ]
        # [tag, start, end, parent index, text parts]
        self.elements = []
        self.open = []
        self.texts = []
        self.feed(source)
        self.close()
        for index in self.open:
            self.elements[index][2] = len(source)

    def _offset(self):
        line, column = self.getpos()
        return self.line_starts[line - 1] + column

    def _add(self, tag, end=None):
        start = self._offset()
        parent = self.open[-1] if self.open else None
        self.elements.append([tag, start, end, parent, []])
        return len(self.elements) - 1

    def handle_starttag(self, tag, attrs):
        if tag in _VOID_TAGS:
            self.handle_startendtag(tag, attrs)
        else:
            self.open.append(self._add(tag))

    def handle_startendtag(self, tag, attrs):
        self._add(tag, end=self._offset() + len(self.get_starttag_text()))

    def handle_endtag(self, tag):
        if tag not in [self.elements[index][0] for index in self.open]:
            return
        end = self.source.index(">", self._offset()) + 1
        while self.open:
            index = self.open.pop()
            self.elements[index][2] = end
            if self.elements[index][0] == tag:
                break

    def handle_data(self, data):
        self.texts.append(data)
        for index in self.open:
            self.elements[index][4].append(data)

    def children(self):
        """Elements by parent, with their tag, start, end and text."""
        result = defaultdict(list)
        for tag, start, end, parent, texts in self.elements:
            # Without blanks: the editor can add or remove some between tags
            result[parent].append((tag, start, end, "".join("".join(texts).split())))
        return result


def _quote_spans(elements):
    """Start and end of the quoted messages (blockquote) of a parsed text."""
    return [
        (start, end)
        for tag, start, end, _p, _t in elements.elements
        if tag == "blockquote"
    ]


def _in_quote(position, quotes):
    return any(start <= position < end for start, end in quotes)


def _find_signature(body, signature):
    """Return the start and end in body of the last copy of signature, found
    by its tags and text: the text editor rewrites the HTML (styles,
    attributes) as soon as the text is edited. None if it is not found."""
    parsed = _HtmlElements(signature)
    sig_elements = parsed.children()[None]
    sig_texts = [text for _tag, _start, _end, text in sig_elements]
    # Only signatures made of elements: text outside them can't be found
    all_text = "".join("".join(parsed.texts).split())
    if not all_text or "".join(sig_texts) != all_text:
        return None
    sig_tags = [tag for tag, _start, _end, _text in sig_elements]
    size = len(sig_elements)
    found = []
    elements = _HtmlElements(body)
    for siblings in elements.children().values():
        for first in range(len(siblings) - size + 1):
            run = siblings[first : first + size]
            if [el[0] for el in run] != sig_tags or [el[3] for el in run] != sig_texts:
                continue
            # The elements must follow each other, with only blanks between
            if all(
                not body[before[2] : after[1]].strip()
                for before, after in zip(run, run[1:], strict=False)
            ):
                found.append((run[0][1], run[-1][2]))
    # A signature can be nested in a copy of itself (e.g. tables): keep the
    # outermost copies, and of them the last one. Copies in a quoted message
    # are not the sender's signature.
    quotes = _quote_spans(elements)
    outermost = [
        span
        for span in found
        if not any(o[0] <= span[0] and span[1] <= o[1] and o != span for o in found)
        and not _in_quote(span[0], quotes)
    ]
    return max(outermost) if outermost else None


def replace_signature(body, old_sig, new_sig):
    """Return body with the last copy of the signature old_sig replaced by
    new_sig, or body unchanged if old_sig is not found in it. Only the
    signature is replaced: the rest of the text is kept as it is."""
    if not body or not old_sig.strip() or old_sig == new_sig:
        return body
    # Markup.replace() would escape the signatures: work on plain text
    body = str(body)
    span = _find_signature(body, old_sig)
    if span:
        return body[: span[0]] + new_sig + body[span[1] :]
    # Signature with text outside elements: only found as it is
    quotes = _quote_spans(_HtmlElements(body))
    start = body.rfind(old_sig)
    while start >= 0 and _in_quote(start, quotes):
        start = body.rfind(old_sig, 0, start)
    if start < 0:
        return body
    return body[:start] + new_sig + body[start + len(old_sig) :]


class CommunicationJob(models.Model):
    """Communication Jobs are task that will either generate and send
    an e-mail or print a document when executed.

    It is useful to keep a history of the communication sent to partners
    and to send again (or print again) a particular communication.

    It is also useful to batch send communications without manually looking
    for which one to send by e-mail and which one to print.
    """

    _name = "partner.communication.job"
    _description = "Communication Job"
    _rec_name = "subject"
    _order = "date desc,sent_date desc"
    _check_company_auto = True
    _inherit = [
        "partner.communication.defaults",
        "mail.activity.mixin",
        "mail.thread",
    ]

    ##########################################################################
    #                                 FIELDS                                 #
    ##########################################################################
    config_id = fields.Many2one(
        "partner.communication.config",
        "Type",
        required=True,
        default=lambda s: s.env.ref("partner_communication.default_communication"),
        index=True,
        ondelete="cascade",
    )
    model = fields.Char(related="config_id.model_id.model")
    partner_id = fields.Many2one(
        "res.partner",
        "Send to",
        required=True,
        ondelete="cascade",
        index=True,
        check_company=True,
    )
    company_id = fields.Many2one(
        "res.company", compute="_compute_company", store=True, index=True
    )
    country_id = fields.Many2one(
        related="partner_id.country_id",
        readonly=False,
        search="_search_country_id",
    )
    parent_id = fields.Many2one(related="partner_id.parent_id", readonly=False)
    object_ids = fields.Char("Resource ids", required=True)
    date = fields.Datetime(default=fields.Datetime.now, index=True)
    sent_date = fields.Datetime(copy=False, index=True)
    state = fields.Selection(
        [
            ("pending", "Pending"),
            ("done", "Done"),
            ("cancel", "Cancelled"),
            ("failure", "Failure"),
            ("processing", "Processing"),
        ],
        default="pending",
        tracking=True,
        copy=False,
        index=True,
    )
    need_call = fields.Selection(
        [
            ("before_sending", "Before the communication is sent"),
            ("after_sending", "After the communication is sent"),
        ],
        help="Indicates we should have a personal contact with the partner",
    )
    auto_send = fields.Boolean(
        help="Job is processed at creation if set to true", copy=False
    )
    send_mode = fields.Selection("send_mode_select", index=True)
    email_template_id = fields.Many2one(
        "mail.template",
        compute="_compute_email_template_id",
        store=True,
        readonly=False,
    )
    email_id = fields.Many2one(
        "mail.mail", "Generated e-mail", readonly=True, index=True, copy=False
    )
    body_html = fields.Html(sanitize=False, compute="_compute_content", store=True)
    pdf_page_count = fields.Integer("Page count", readonly=True)
    attachments_object_ids = fields.Char(
        help="Resource ids used when the attachments were generated. Used to "
        "regenerate the attachments only when the resources changed.",
        copy=False,
        readonly=True,
    )
    subject = fields.Char(compute="_compute_content", store=True)
    email_from = fields.Char(compute="_compute_content", store=True)
    reply_to = fields.Char(compute="_compute_content", store=True)
    attachment_ids = fields.One2many(
        "partner.communication.attachment",
        "communication_id",
        string="Attachments",
        readonly=False,
    )
    ir_attachment_ids = fields.Many2many(
        "ir.attachment",
        string="Attachments",
        compute="_compute_ir_attachments",
        inverse="_inverse_ir_attachments",
        domain=[("report_id", "!=", False)],
        readonly=False,
    )
    ir_attachment_tmp = fields.Many2many(
        "ir.attachment",
        string="Attachments",
        compute="_compute_void",
        inverse="_inverse_ir_attachment_tmp",
        readonly=False,
    )
    printed_pdf_data = fields.Binary(
        help="Technical field used when the report was not sent to printer "
        "but to client in order to download the result afterwards."
    )
    printed_pdf_name = fields.Char(compute="_compute_print_pdfname")

    printer_output_tray_id = fields.Many2one(
        "printing.tray.output", "Printer Output Bin"
    )

    sms_cost = fields.Float()
    signature_user_id = fields.Many2one(
        "res.users",
        compute="_compute_signature_user_id",
        readonly=False,
        help="Technical field: user whose signature is in the text being edited, "
        "to replace it when the sender changes in the form.",
    )

    def _compute_signature_user_id(self):
        # No dependency on purpose: keeps the previous sender in the form
        for job in self:
            job.signature_user_id = job.user_id

    def _compute_ir_attachments(self):
        for job in self:
            job.ir_attachment_ids = job.mapped("attachment_ids.attachment_id")

    @api.depends("config_id", "object_ids")
    def _compute_content(self):
        for job in self:
            template_vals = {}
            template = job.email_template_id
            if template:
                try:
                    template_vals = template.with_context(
                        lang=job.partner_id.lang
                    )._generate_template(
                        job.ids, ["body_html", "subject", "email_from", "reply_to"]
                    )
                except QWebException as e:
                    _logger.error("Error during template rendering for job %s", job.id)
                    if job.state == "pending":
                        job.with_delay_sh(
                            "write",
                            {"state": "failure", "body_html": str(e)},
                            channel="root.partner_communication",
                        )
            if job.id in template_vals:
                job.body_html = template_vals[job.id]["body_html"]
                job.subject = template_vals[job.id]["subject"]
                job.email_from = template_vals[job.id]["email_from"]
                job.reply_to = template_vals[job.id]["reply_to"]
            else:
                job.body_html = job.body_html
                job.subject = job.subject
                job.email_from = job.email_from
                job.reply_to = job.reply_to

    def count_pdf_page(self):
        skip_count = self.env.context.get("skip_pdf_count")
        if not skip_count:
            for record in self.filtered("report_id"):
                if record.send_mode == "physical":
                    try:
                        report = record.report_id.with_context(
                            lang=record.partner_id.lang, must_skip_send_to_printer=True
                        ).sudo()
                        pdf_str = report._render_qweb_pdf(
                            report.report_name, record.ids
                        )
                        pdf = PdfFileReader(BytesIO(pdf_str[0]))
                        record.pdf_page_count = pdf.getNumPages()
                    except Exception:
                        record.pdf_page_count = 0

    def _inverse_ir_attachments(self):
        attach_obj = self.env["partner.communication.attachment"]
        for job in self:
            for attachment in job.ir_attachment_ids:
                if attachment not in job.attachment_ids.mapped("attachment_id"):
                    if not attachment.report_id and not self.env.context.get(
                        "no_print"
                    ):
                        raise UserError(
                            _(
                                "Please select a printing configuration for the "
                                "attachments you add."
                            )
                        )
                    attach_obj.create(
                        {
                            "name": attachment.name,
                            "communication_id": job.id,
                            "report_name": attachment.report_id.report_name or "",
                            "attachment_id": attachment.id,
                        }
                    )
            # Remove deleted attachments
            job.attachment_ids.filtered(
                lambda a, _job=job: a.attachment_id not in _job.ir_attachment_ids
            ).unlink()

    def _compute_void(self):
        pass

    def _inverse_ir_attachment_tmp(self):
        for job in self:
            for attachment in job.ir_attachment_tmp:
                attachment.write(
                    {
                        "res_model": "partner.communication.job",
                        "res_id": job.id,
                        "report_id": self.env.ref(
                            "partner_communication.report_a4_communication"
                        ).id,
                    }
                )
            job.ir_attachment_ids = [
                (4, attachment.id) for attachment in job.ir_attachment_tmp
            ]
            self._inverse_ir_attachments()

    def _search_country_id(self, operator, value):
        return [("partner_id.country_id", operator, value)]

    @api.depends("partner_id", "object_ids")
    def _compute_company(self):
        """
        Rule for setting company:
            1. Check the related records and use the company set in those
            2. Check for a company linked to the partner
            3. Look if a company exists at the country of the partner
            4. Call a fallback function that can provide a custom rule for finding a
               company
        """
        for job in self:
            company = job.partner_id.company_id
            first_object = job.object_ids and job.get_objects()[:1]
            if (
                first_object
                and hasattr(first_object, "company_id")
                and first_object.company_id
            ):
                company = first_object.company_id
            if not company:
                company = self._fallback_company()
            job.company_id = company

    def _fallback_company(self):
        # Used when company couldn't be found with the partner
        return self.env.company

    @api.depends("config_id")
    def _compute_email_template_id(self):
        for job in self:
            if job.state in ("processing", "done"):
                continue
            job.email_template_id = job.config_id.email_template_id

    @api.model
    def send_mode_select(self):
        return [
            ("digital", _("By e-mail")),
            ("physical", _("Print report")),
            ("both", _("Both")),
            ("sms", _("SMS")),
        ]

    def _compute_print_pdfname(self):
        for job in self:
            job.printed_pdf_name = (
                f"{fields.Date.to_string(job.sent_date)}_"
                f"{job.partner_id.ref}_{job.subject}.pdf"
            )

    ##########################################################################
    #                              ORM METHODS                               #
    ##########################################################################
    @api.model_create_multi
    def create(self, vals_list):
        """If a pending communication for same partner exists,
        add the object_ids to it. Otherwise, create a new communication.
        opt-out partners won't create any communication.
        """
        updated = self.browse()
        for vals in vals_list.copy():
            # Object ids accept lists, integer or string values. It should contain
            # a comma separated list of integers
            object_ids = vals.get("object_ids")
            if isinstance(object_ids, list):
                vals["object_ids"] = ",".join(map(str, object_ids))
            elif object_ids:
                vals["object_ids"] = str(object_ids)
            else:
                vals["object_ids"] = str(vals["partner_id"])

            same_job_search = [
                ("partner_id", "=", vals.get("partner_id")),
                ("config_id", "=", vals.get("config_id")),
                (
                    "config_id",
                    "!=",
                    self.env.ref("partner_communication.default_communication").id,
                ),
                ("state", "in", ["pending", "failure"]),
            ] + self.env.context.get("same_job_search", [])
            job = self.search(same_job_search, limit=1)

            if job and not job.config_id.forbid_merging:
                job.object_ids = job.object_ids + "," + vals["object_ids"]
                job.refresh_text()
                if job.auto_send:
                    job.send()
                updated += job
                vals_list.remove(vals)

            self._get_default_vals(vals)

        created = super().create(vals_list)

        for vals, job in zip(vals_list, created, strict=True):
            # Prevent creating unwanted jobs (inactive config)
            if not job.config_id.active:
                created -= job
                job.unlink()
                continue

            # Determine send mode
            send_mode = job.config_id.get_inform_mode(job.partner_id)

            if "send_mode" not in vals and "default_send_mode" not in self.env.context:
                # The pages are counted once below, not at each write
                job.with_context(skip_pdf_count=True).send_mode = send_mode[0]
            if (
                "auto_send" not in vals
                and "default_auto_send" not in self.env.context
                and send_mode[1]
            ):
                job.auto_send = send_mode[1]

            job.set_attachments()
            if job.send_mode in ("both", "physical"):
                job.count_pdf_page()

            # Difference between send_mode of partner and send_mode of job
            if send_mode[0] != job.send_mode:
                if "only" in job.partner_id.global_communication_delivery_preference:
                    # Send_mode chosen by the employee is not compatible
                    # So we remove it and an employee must set it manually afterward
                    job.send_mode = ""

            if job.need_call == "before_sending":
                job.schedule_call()
            if job.auto_send:
                # T2221 Using a job avoids multiple sends in case of rollbacks
                job.with_delay_sh(
                    "send",
                    eta=10,
                    max_retries=1,
                    description="Autosend communication",
                    channel="root.partner_communication",
                    identity_key=f"{self._name}.send.{job.config_id.id}+{job.partner_id.id}",
                )

        return updated + created

    @api.model
    def _get_dynamic_user(self, config, object_ids_str):
        """
        Check if config is dynamic and has a sender field,
        parse the first ID from object_ids,
        load the record from config.model_id.model,
        retrieve the user via sender_field_id.name
        (use the first if multiple), and return None if none is found.
        """
        if config.send_from != "dynamic" or not config.sender_field_id:
            return None  # Not dynamic, or no field chosen

        if not object_ids_str:
            return None

        first_id_str = object_ids_str.split(",")[0].strip()
        if not first_id_str.isdigit():
            return None

        object_id = int(first_id_str)
        model_name = config.model_id.model
        if not model_name:
            return None

        related_object = config.env[model_name].browse(object_id)
        if not related_object:
            return None

        field_name = config.sender_field_id.name
        if not hasattr(related_object, field_name):
            return None

        user_id = related_object[field_name]
        if not user_id:
            return None

        # If multiple users returned, pick the first
        if len(related_object) > 1:
            user_id = user_id[0]

        return user_id

    @api.model
    def _get_default_vals(self, vals, default_vals=None):
        """
        Used at record creation to find default values given the config of the
        communication.
        :param vals: dict: record values
        :param default_vals: list of fields to copy from config to job.
        :return: config record to use in inheritances.
                 The vals dict is updated.
        """
        if default_vals is None:
            default_vals = []
        default_vals.extend(
            [
                "report_id",
                "need_call",
                "print_if_not_email",
            ]
        )

        partner = self.env["res.partner"].browse(vals.get("partner_id"))
        lang_of_partner = self.env["res.lang"].search(
            [("code", "like", partner.lang or self.env.lang)]
        )
        config = self.config_id.browse(vals["config_id"]).with_context(
            lang=lang_of_partner.code
        )

        # Determine user by default : take in config or employee
        default_config = config.get_default_config(lang_of_partner)
        if not vals.get("user_id"):
            # responsible for the communication is user specified in the print_config
            # or user specified in the config itself
            # or the current user
            user_id = self.env.uid
            if default_config.user_id:
                user_id = default_config.user_id.id
            elif config.send_from == "dynamic":
                dynamic_user = self._get_dynamic_user(config, vals.get("object_ids"))
                if dynamic_user:
                    user_id = dynamic_user.id
            elif config.user_id:
                user_id = config.user_id.id
            vals["user_id"] = user_id

        if not vals.get("printer_output_tray_id"):
            if default_config.printer_output_tray_id:
                vals["printer_output_tray_id"] = (
                    default_config.printer_output_tray_id.id
                )

        # Check all default_vals fields
        for default_val in default_vals:
            if default_val not in vals:
                value = getattr(default_config, default_val, False) or getattr(
                    config, default_val, False
                )
                if default_val.endswith("_id"):
                    value = value.id
                vals[default_val] = value

        return config

    def write(self, vals):
        object_ids = vals.get("object_ids")
        if isinstance(object_ids, list):
            vals["object_ids"] = ",".join(map(str, object_ids))
        elif object_ids:
            vals["object_ids"] = str(object_ids)
        if "send_mode" in vals or "config_id" in vals:
            # The attachments depend on the send mode and the config:
            # regenerate them
            vals["attachments_object_ids"] = False

        super().write(vals)

        if vals.get("body_html") or vals.get("send_mode") == "physical":
            self.count_pdf_page()

        if "need_call" in vals or "state" in vals:
            for job in self:
                # if the call must be done after the sending, we unlink all activities
                # associated with the job (as for the moment, there is only one activity
                # type)
                if job.need_call == "after_sending" and job.state == "pending":
                    job.activity_ids.unlink()

                # if the call must be done before the sending, and if there isn't an
                # activity already scheduled, we schedule a new activity
                # (there's only one activity type associated with the communication job)
                if (
                    job.need_call == "before_sending" and job.state == "pending"
                ) and not job.activity_ids:
                    job.with_user(job.user_id.id).schedule_call()

        return True

    ##########################################################################
    #                             PUBLIC METHODS                             #
    ##########################################################################
    def send(self):
        """
        Executes the job asynchronously for each communication task.
        This ensures that each job is processed independently in the queue.
        """
        # If only one job is asked, run synchronously
        if len(self) == 1:
            self = self.with_context(queue_job__no_delay=True)
            if self.state == "pending" and not self.send_mode:
                raise UserError(
                    _(
                        "This communication has no send mode, so it cannot be sent."
                        " Choose below how it should go out and save."
                    )
                )

        # Filter "pending" tasks
        todo = self.filtered(
            lambda j: j.state == "pending"
            and j.send_mode
            and not (j.need_call == "before_sending" and j.activity_ids)
        )
        todo.write({"state": "processing"})

        # Process SMS jobs asynchronously
        sms_jobs = todo.filtered(lambda j: j.send_mode == "sms")
        if sms_jobs:
            sms_jobs._send_by_sms()

        # Process physical print jobs asynchronously
        physical_modes = ["physical"]
        digital_modes = ["digital"]
        if self.env.context.get("origin") == "both_print":
            physical_modes.append("both")
        else:
            digital_modes.append("both")
        to_print = todo.filtered(lambda j: j.send_mode in physical_modes)
        if to_print:
            to_print._print_batch()

        # Process email jobs (digital or both) asynchronously
        email_jobs = todo.filtered(lambda j: j.send_mode in digital_modes)
        for job in email_jobs:
            job.with_delay_sh(
                "_send_mail_asynchronous",
                channel=_JOB_CHANNEL,
                priority=50,
                identity_key=self._name + "._send_mail." + str(job.id),
            )

        return self.download_data()

    def schedule_call(self):
        self.ensure_one()
        self.activity_schedule(
            "mail.mail_activity_data_call",
            summary="Call " + self.partner_id.name,
            user_id=self.user_id.id,
            note=f"Call {self.partner_id.name} at (phone) "
            f"{self.partner_id.phone or self.partner_id.mobile} regarding "
            f"the communication.",
        )

    def cancel(self):
        self.mapped("activity_ids").unlink()
        return self.write({"state": "cancel"})

    def reset(self):
        self.mapped("attachment_ids").write({"printed_pdf_data": False})
        self.write(
            {
                "state": "pending",
                "sent_date": False,
                "email_id": False,
                "printed_pdf_data": False,
            }
        )
        return True

    def _send_by_sms(self):
        """
        Sends communication jobs with SMS 939 service.
        :return: list of sms_texts
        """
        for job in self.filtered("partner_id.mobile"):
            job.with_delay_sh(
                "_send_by_sms_asynchronous",
                channel=_JOB_CHANNEL,
                priority=40,
                identity_key=self._name + "._send_sms." + str(job.id),
            )

    def _convert_html_for_sms(self):
        """
        Converts HTML into simple text for SMS.
        First replace links with short links using Link Tracker.
        Then clean HTML using BeautifulSoup library.
        :return: Clean text with short links for SMS use.
        """
        self.ensure_one()
        source_id = self.config_id.source_id.id
        paragraph_delimiter = "###P###"
        sms_medium_id = self.env.ref("mass_mailing_sms.utm_medium_sms").id

        def _replace_link(match):
            full_link = match.group(1).replace("&amp;", "&").strip()
            parsed_link = urlparse(full_link)
            if full_link.startswith(("?", "#")) or parsed_link.scheme not in (
                "",
                "http",
                "https",
            ):
                # Don't track phone, email or anchor links: keep the bare target
                return parsed_link.path
            # Reuse the tracker of the same URL (normalized by link.tracker)
            return (
                self.env["link.tracker"]
                .search_or_create(
                    [
                        {
                            "url": full_link,
                            "medium_id": sms_medium_id,
                            "source_id": source_id,
                        }
                    ]
                )
                .short_url
            )

        body = self.body_html.replace("\n", " ").replace(
            "</p>", "</p>" + paragraph_delimiter
        )
        body = re.sub(r'<a[^>]*href="([^"]*)"[^>]*>.*?</a>', _replace_link, body)
        body = re.sub(r"[ \t\r\f\v]+", " ", body)
        body = re.sub(r"<br>|<br/>", "\n", body)
        soup = BeautifulSoup(body, "lxml")
        text = soup.get_text().replace(paragraph_delimiter, "\n\n")
        text = re.sub(r" {2,}", " ", sanitize_gsm7(text))
        return "\n".join([t.strip() for t in text.split("\n")])

    def refresh_text(self):
        """Regenerate the text. The attachments are only regenerated if the
        resources of the communication changed since they were generated.
        """
        outdated = self.filtered(lambda j: j.attachments_object_ids != j.object_ids)
        outdated.mapped("attachment_ids").unlink()
        failed = outdated.set_attachments()
        jobs = self - failed
        # Counting the pages renders the PDF: it is done once, in a queue job
        jobs.with_context(skip_pdf_count=True)._compute_content()
        jobs.filtered(lambda j: j.state == "failure").write({"state": "pending"})
        jobs._schedule_page_count()
        return True

    def _schedule_page_count(self):
        for job in self.filtered(lambda j: j.report_id and j.send_mode == "physical"):
            job.with_delay_sh(
                "count_pdf_page",
                channel="root.partner_communication",
                identity_key=f"{self._name}.count_pdf_page.{job.id}",
                priority=500,
            )

    def quick_refresh(self):
        # Only refresh text and subject, all at once
        jobs = self.filtered("email_template_id").filtered("object_ids")
        template = jobs.mapped("email_template_id")
        if len(template) > 1:
            raise UserError(_("This is only possible for one template at time"))
        # Without preview language, each job is rendered in its partner language
        lang = self.env.context.get("lang_preview")
        if lang:
            template = template.with_context(template_preview_lang=lang)
        values = template._generate_template(jobs.ids, ["body_html", "subject"])
        # Skip the page count, it would render the PDF (wkhtmltopdf) at each write
        for job in jobs.with_context(skip_pdf_count=True):
            job.write(
                {
                    "body_html": values[job.id]["body_html"],
                    "subject": values[job.id]["subject"],
                }
            )
        return True

    @api.onchange("user_id")
    def _onchange_user_id_signature(self):
        """Replace the signature of the previous sender in the text by the one
        of the new sender. The rest of the text, possibly written by hand, is
        kept. The text is unchanged if the previous signature is not exactly in
        it (removed or edited by hand, or no signature for this send mode).
        """
        old_user = self.signature_user_id or self._origin.user_id
        if old_user and self.user_id and old_user != self.user_id:
            # The language the text was generated in
            lang = (self._origin.partner_id or self.partner_id).lang
            self.body_html = replace_signature(
                self.body_html,
                str(old_user.with_context(lang=lang).signature or ""),
                str(self.user_id.with_context(lang=lang).signature or ""),
            )
        self.signature_user_id = self.user_id

    @api.onchange("config_id", "partner_id")
    def onchange_config_id(self):
        self.user_id = self.config_id.user_id or self.env.user
        if self.config_id and self.partner_id:
            send_mode = self.config_id.get_inform_mode(self.partner_id)
            self.send_mode = send_mode[0]
        # set default fields
        partner_id = None
        if self.partner_id:
            partner_id = self.partner_id.id
        default_vals = {"config_id": self.config_id.id, "partner_id": partner_id}
        self._get_default_vals(default_vals)
        for key, val in list(default_vals.items()):
            if key.endswith("_id"):
                val = getattr(self, key).browse(val)
            setattr(self, key, val)

    def open_related(self):
        object_strings = ",".join(self.mapped("object_ids"))
        object_ids = list(map(int, object_strings.split(",")))
        action = {
            "name": _("Related objects"),
            "type": "ir.actions.act_window",
            "view_mode": "form,list",
            "res_model": self.mapped("config_id").model,
            "context": self.with_context(group_by=False).env.context,
            "target": "current",
        }
        if len(object_ids) > 1:
            action.update(
                {"view_mode": "list,form", "domain": [("id", "in", object_ids)]}
            )
        else:
            action["res_id"] = object_ids[0]

        return action

    def get_objects(self):
        model = list(set(self.mapped("config_id.model")))
        assert len(model) == 1
        object_ids = list()
        object_id_strings = self.mapped("object_ids")
        for id_strings in object_id_strings:
            unlist_string = id_strings.strip("[]")
            object_ids += list(map(int, unlist_string.split(",")))
        return self.env[model[0]].browse(set(object_ids))

    def set_attachments(self):
        """
        Generates attachments for the communication and link them to the
        communication record.
        """
        attachment_obj = self.env["partner.communication.attachment"]
        failed = self.env[self._name]
        for job in self.with_context(must_skip_send_to_printer=True):
            if job.config_id.attachments_function:
                try:
                    with self.env.cr.savepoint():
                        binaries = getattr(
                            job.with_context(lang=job.partner_id.lang),
                            job.config_id.attachments_function,
                            dict,
                        )()
                        if binaries and isinstance(binaries, dict):
                            for name, data in list(binaries.items()):
                                attachment_id = attachment_obj.create(
                                    {
                                        "name": name,
                                        "communication_id": job.id,
                                        "report_name": data[0],
                                        "data": data[1],
                                    }
                                )
                                job.attachment_ids += attachment_id
                except Exception:
                    _logger.error("Error during attachment creation", exc_info=True)
                    if job.state == "pending":
                        job.write(
                            {
                                "state": "failure",
                                "body_html": "Error in attachments creation.",
                            }
                        )
                    failed += job
                    continue
            job.attachments_object_ids = job.object_ids
        self._compute_ir_attachments()
        return failed

    def preview_pdf(self):
        preview_model = "partner.communication.pdf.wizard"
        preview = self.env[preview_model].create({"communication_id": self.id})
        return {
            "name": _("Preview"),
            "type": "ir.actions.act_window",
            "view_mode": "form",
            "res_model": preview_model,
            "res_id": preview.id,
            "context": self.env.context,
            "target": "new",
        }

    def preview_pdf_report(self):
        self.ensure_one()
        # The printing JS handler only reads force_print_to_client from the action
        # context: without it, reports set to "Send to Printer" are printed.
        return self.report_id.with_context(
            lang=self.partner_id.lang,
            must_skip_send_to_printer=True,
            force_print_to_client=True,
        ).report_action(self.ids, config=False)

    def download_data(self):
        action = {
            "type": "ir.actions.act_window",
            "view_mode": "list,form",
            "res_model": self._name,
            "domain": [("id", "in", self.ids)],
            "name": _("Send result"),
        }
        to_download = self.filtered("printed_pdf_data")
        if to_download:
            # Redirect user for fetching the printed data
            res_wizard = self.env[
                "partner.communication.download.print.job.wizard"
            ].create({"communication_job_ids": [(6, 0, to_download.ids)]})
            action.update(
                {
                    "view_mode": "form",
                    "res_model": "partner.communication.download.print.job.wizard",
                    "res_id": res_wizard.id,
                    "target": "new",
                    "domain": [],
                }
            )
        return action

    @api.model
    def get_snippet(self, snippet_name, strip_html=False):
        result = (
            self.env["communication.snippet"]
            .search([("name", "=", snippet_name)], limit=1)
            .snippet_text
        ) or ""
        if strip_html:
            result = html2plaintext(result)
        return result

    ##########################################################################
    #                             PRIVATE METHODS                            #
    ##########################################################################
    def _send_mail_asynchronous(self):
        """Send the communication by e-mail."""
        self.ensure_one()
        partner = self.partner_id
        email = self.email_id
        if not email:
            email_vals = {
                "recipient_ids": [Command.link(partner.id)],
                "communication_config_id": self.config_id.id,
                "body": self.body_html,
                "body_html": self.body_html,
                "subject": self.subject,
                "attachment_ids": [(6, 0, self.ir_attachment_ids.ids)],
                "auto_delete": False,
                "model": self._name,
                "res_id": self.id,
                "email_from": self.email_from,
                "reply_to": self.reply_to,
            }
            if "default_email_vals" in self.env.context:
                email_vals.update(self.env.context["default_email_vals"])

            email = self.env["mail.mail"].create(email_vals)
            self.email_id = email

        if email.state != "sent":
            email.send(raise_exception=True)

        if email.state != "exception":
            # Subscribe author to thread, so that the reply
            # notifies the author.
            self.message_subscribe(self.user_id.partner_id.ids)
            self._job_sent("digital")
        else:
            raise UserError(
                _("Error sending e-mail: %s") % self.email_id.failure_reason
            )

    def _print_batch(self):
        name = self.env.user.name
        # In case the report is downloaded by the client, we don't want to delay the
        # job, so that the client can download the report immediately.
        for report in self.mapped("report_id"):
            if report.behaviour()["action"] == "client":
                self = self.with_context(queue_job__no_delay=True)
                break

        # Batch print communications of same type (if no attachments)
        batch_print = {
            lang: defaultdict(lambda: self.env[self._name])
            for lang in list(set(self.mapped("partner_id.lang")))
        }
        for job in self:
            if job.attachment_ids:
                print_name = name[:3] + " " + (job.subject or "")
                job.with_company(job.company_id).with_delay_sh(
                    "_print_job_asynchronous",
                    print_name,
                    channel=_JOB_CHANNEL + ".print_individual",
                    identity_key=self._name + "._print." + str(job.ids),
                )
            else:
                batch_print[job.partner_id.lang][job.config_id.name] += (
                    job.with_company(job.company_id)
                )

        for configs in batch_print.values():
            for config, jobs in configs.items():
                print_name = name[:3] + " " + config
                jobs.with_delay_sh(
                    "_print_job_asynchronous",
                    print_name,
                    channel=_JOB_CHANNEL,
                    identity_key=self._name + "._print." + str(jobs.ids),
                )
        return self.download_data()

    def _print_job_asynchronous(self, print_name):
        if len(self) > 1:
            # Make sure we have the lock and don't restart the job (duplicate printings)
            self.env.cr.execute(
                "SELECT id FROM partner_communication_job"
                " WHERE id = ANY(%s)"
                " FOR UPDATE",
                (self.ids,),
            )
        # Print letters
        print_options = self._print_letter(print_name)
        output_tray = print_options["output_tray"]

        # Print attachments in the same output_tray
        self.mapped("attachment_ids").print_attachments(
            output_tray=output_tray,
        )
        self._job_sent("physical")

    def _send_by_sms_asynchronous(self):
        self.ensure_one()
        sms_text = self._convert_html_for_sms()
        self.env["sms.sms"].create(
            {
                "number": self.partner_id.mobile,
                "body": sms_text,
                "partner_id": self.partner_id.id,
            }
        ).send(raise_exception=True)
        self._job_sent("sms")
        _logger.debug("SMS length: %s", len(sms_text))

    def _notify_get_reply_to(
        self, default=None, records=None, company=None, doc_names=None
    ):
        res = dict.fromkeys(self.ids, default)
        for job in self.filtered("email_template_id"):
            res.update(job.email_template_id._render_field("reply_to", job.ids))
        return res

    def _job_sent(self, send_mode):
        """Called when jobs were successfully sent.
        :args: send_mode: the send_mode of the job (physical/digital)
        """
        both_mode = self.filtered(lambda j: j.send_mode == "both")
        regular_modes = self - both_mode
        regular_modes.write({"state": "done", "sent_date": fields.Datetime.now()})
        for job in both_mode:
            job.write(
                {
                    "state": "pending",
                    "send_mode": "digital" if send_mode == "physical" else "physical",
                }
            )
            job.refresh_text()
        # Schedule a call if required after sending
        for job in self.filtered(lambda j: j.need_call == "after_sending"):
            job.with_user(job.user_id.id).schedule_call()

    def _print_letter(self, print_name, **print_options):
        """
        Sends the communication to the printer.
        Returns all configuration needed for printing the jobs.
        :param print_name: name of the document sent to the printer
        :param print_options: use inheritance to add printing options like duplex
                              printing
        :return: output_tray used to print letter
        """
        lang = list(set(self.mapped("partner_id.lang")))
        if len(lang) > 1:
            raise UserError(_("Cannot print multiple langs at the same time."))
        lang = lang[0]

        # Get report
        report = self.mapped("report_id").with_context(
            print_name=print_name, lang=lang, must_skip_send_to_printer=True
        )
        # Get communication config of language
        config_lang = self.mapped("config_id.default_config_ids").filtered(
            lambda c: c.lang_id.code == lang
        )

        if len(report) > 1 or len(config_lang) > 1:
            raise UserError(
                _("Cannot print multiple communication types at the same time.")
            )

        behaviour = report.behaviour()

        print_options["doc_format"] = report.report_type
        print_options["action"] = behaviour["action"]

        # The get the print options in the following order of priority:
        # - partner.communication.job (only for output bin)
        # - partner.communication.config
        # - ir.actions.report
        # (behaviour: which can be specific for the user currently logged in)
        def get_first(source):
            return next((v for v in source if v), False)

        print_options["output_tray"] = get_first(
            (
                self[:1].printer_output_tray_id.system_name,
                config_lang.printer_output_tray_id.system_name,
                behaviour["output_tray"],
            )
        )
        print_options["input_tray"] = get_first(
            (config_lang.printer_input_tray_id.system_name, behaviour["input_tray"])
        )

        to_print = report._render_qweb_pdf(report, res_ids=self.ids)
        printer = behaviour["printer"].with_context(lang=lang)
        if behaviour["action"] == "server" and printer:
            # Get pdf should directly send it to the printer
            printer.print_document(report, to_print[0], **print_options)
        else:
            # Store result in one communication
            # (for later download from the result wizard)
            self[:1].printed_pdf_data = base64.b64encode(to_print[0])

        return print_options

    @api.model
    def vacuum_old_attachments(self, years=2, batch=500, max_seconds=120):
        """Delete the attachments of communication jobs older than `years`.

        T3374: the previous DB-only cron deleted every match in a single
        transaction. Once a busy week crossed the rolling cutoff it could no
        longer finish within the 300s cron limit, and each kill discarded the
        work and retried the same slice forever. Committing per batch means a
        timeout keeps what was already deleted.
        """
        cutoff = fields.Datetime.subtract(fields.Datetime.now(), years=years)
        removed = 0
        freed = 0
        deadline = time.time() + max_seconds
        while time.time() < deadline:
            jobs = self.search(
                [("date", "<", cutoff), ("attachment_ids", "!=", False)],
                order="date asc",
                limit=batch,
            )
            if not jobs:
                break
            job_attachments = jobs.mapped("attachment_ids")
            orphans = self.env["ir.attachment"].search(
                [("res_model", "=", self._name), ("res_id", "in", jobs.ids)]
            ) - job_attachments.mapped("attachment_id")
            removed += len(orphans) + len(job_attachments)
            freed += sum(orphans.mapped("file_size")) + sum(
                job_attachments.mapped("attachment_id.file_size")
            )
            orphans.unlink()
            job_attachments.unlink()
            self.env.cr.commit()  # pylint: disable=invalid-commit
        # Print results saved directly on jobs without any wrapper
        while time.time() < deadline:
            printed = self.env["ir.attachment"].search(
                [
                    ("res_model", "=", self._name),
                    ("res_field", "=", "printed_pdf_data"),
                    ("create_date", "<", cutoff),
                ],
                limit=batch,
            )
            if not printed:
                break
            removed += len(printed)
            freed += sum(printed.mapped("file_size"))
            printed.unlink()
            self.env.cr.commit()  # pylint: disable=invalid-commit
        _logger.info(
            "Vacuum old attachments: removed %s attachments, freed %.1f MB",
            removed,
            freed / 1e6,
        )
        return True
