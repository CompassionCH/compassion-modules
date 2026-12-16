import re

from odoo.tests import Form
from odoo.tests.common import TransactionCase, tagged

from ..models.communication_job import replace_signature


@tagged("post_install", "-at_install")
class TestSenderSignature(TransactionCase):
    """The signature at the end of a communication follows its sender."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        users = cls.env["res.users"].with_context(no_reset_password=True)
        signature_is_stored = not users._fields["signature"].compute
        cls.users = []
        for name in ("Alice Sender", "Bruno Sender", "Carla Sender"):
            vals = {"name": name, "login": name.lower().replace(" ", ".")}
            if signature_is_stored:
                vals["signature"] = (
                    f"<table><tr><td><b>{name}</b></td></tr>"
                    "<tr><td>Compassion</td></tr></table>"
                )
            user = users.create(vals)
            if "hr.employee" in cls.env:
                # Signatures built from the employee data (name, job, photo)
                cls.env["hr.employee"].create(
                    {"name": name, "user_id": user.id, "job_title": "Tester"}
                )
            cls.users.append(user)
        cls.user_a, cls.user_b, cls.user_c = cls.users
        cls.partner = cls.env["res.partner"].create(
            {"name": "Signature Test Partner", "email": "sig@example.com"}
        )
        cls.config = cls.env.ref("partner_communication.default_communication")

    def _signature(self, user):
        return str(user.with_context(lang=self.partner.lang).signature)

    def _new_job(self):
        job = self.env["partner.communication.job"].create(
            {
                "config_id": self.config.id,
                "partner_id": self.partner.id,
                "object_ids": self.partner.id,
                "user_id": self.user_a.id,
                "send_mode": "digital",
            }
        )
        # Text generated from the template first, as for a real communication
        self.assertTrue(job.body_html)
        job.body_html = (
            "<p>Hello</p><p>Text written for the sponsor.</p>"
            f"<p>{self._signature(self.user_a)}</p>"
        )
        return job

    def test_signatures_differ(self):
        self.assertNotEqual(self._signature(self.user_a), self._signature(self.user_b))

    def test_sender_change_by_code_keeps_text(self):
        """Only the form swaps the signature: code that changes the sender
        regenerates the text itself if needed."""
        job = self._new_job()
        body = job.body_html
        job.user_id = self.user_b
        self.assertEqual(job.body_html, body)

    def test_signature_removed_by_hand_is_kept_removed(self):
        job = self._new_job()
        body = "<p>Hello</p><p>No signature here.</p>"
        job.body_html = body
        with Form(job) as form:
            form.user_id = self.user_b
            self.assertEqual(str(form.body_html), body)
        self.assertEqual(job.body_html, body)

    def test_last_signature_is_replaced(self):
        """The signature is the last block: an earlier copy (e.g. a quoted
        message) is left as it is."""
        old = "<p>Alice</p>"
        new = "<p>Bruno</p>"
        quoted = "<p>Hello</p><blockquote><p>Alice</p></blockquote><p>Text</p>"
        self.assertEqual(replace_signature(quoted + old, old, new), quoted + new)
        # Also when found by its text
        edited = '<p style="margin: 0px;">Alice</p>'
        self.assertEqual(replace_signature(quoted + edited, old, new), quoted + new)

    def test_quoted_signature_is_kept(self):
        """A signature removed by hand stays removed: the copy in a quoted
        message is not replaced."""
        new = "<p>Bruno</p>"
        quoted = "<p>Hello</p><blockquote><p>Alice</p></blockquote><p>Text</p>"
        self.assertEqual(replace_signature(quoted, "<p>Alice</p>", new), quoted)
        # Also for a signature only found as it is
        quoted = "<p>Hello</p><blockquote>Alice <b>S</b></blockquote><p>Text</p>"
        self.assertEqual(replace_signature(quoted, "Alice <b>S</b>", new), quoted)

    def test_signature_rewritten_by_editor_is_found_by_text(self):
        """The editor rewrites the HTML of the signature as soon as the text
        is edited: it is found by its text, and only the signature is
        replaced, the rest of the text is kept as it is."""
        old = (
            '<table style="color: red;"><tr><td width="14">Alice&nbsp;Sender'
            "</td></tr><tr><td><table><tr><td>Compassion</td></tr></table>"
            "</td></tr></table>"
        )
        new = "<table><tr><td>Bruno Sender</td></tr></table>"
        before = '<p>Hello&nbsp;<b>typed</b></p>\n<p data-oe-version="1.2">Text</p>'
        after = " after the signature<br>"
        edited = (
            '<table><tbody><tr><td style="color: red; width: 14px;">Alice Sender'
            "</td></tr><tr><td><table><tbody><tr><td>Compassion</td></tr>"
            "</tbody></table></td></tr></tbody></table>"
        )
        self.assertEqual(
            replace_signature(before + edited + after, old, new),
            before + new + after,
        )
        # Edited by hand: the signature is left as it is
        body = before + edited.replace("Alice", "Alicia") + after
        self.assertEqual(replace_signature(body, old, new), body)

    def test_signature_of_several_paragraphs_edited_in_editor(self):
        old = "<p>Alice</p><p>Compassion</p>"
        new = "<p>Bruno</p><p>Compassion</p>"
        body = (
            "<p>Hello</p><p>Text written for the sponsor.</p>"
            '<p style="margin: 0px;">Alice</p>\n<p style="margin: 0px;">Compassion</p>'
        )
        self.assertEqual(
            replace_signature(body, old, new),
            "<p>Hello</p><p>Text written for the sponsor.</p>" + new,
        )
        # The paragraphs must follow each other to be the signature
        body = (
            '<p style="margin: 0px;">Alice</p><p>Text written for the sponsor.</p>'
            "<p>Compassion</p>"
        )
        self.assertEqual(replace_signature(body, old, new), body)

    def test_sender_change_in_form_after_editing_the_text(self):
        job = self._new_job()
        signature = self._signature(self.user_a)
        # As the editor does: the text is typed in, the signature rewritten
        edited = (
            str(job.body_html)
            .replace("Hello", "Hello, typed in the form")
            .replace(signature, re.sub(r">\s*<", ">\n  <", signature))
        )
        self.assertNotIn(signature, edited)
        with Form(job) as form:
            form.body_html = edited
            form.user_id = self.user_b
            self.assertIn(self._signature(self.user_b), form.body_html)
            self.assertNotIn(self.user_a.name, form.body_html)
            self.assertIn("Hello, typed in the form", form.body_html)
        self.assertIn(self._signature(self.user_b), job.body_html)

    def test_sender_change_in_form_updates_text_before_saving(self):
        job = self._new_job()
        with Form(job) as form:
            form.user_id = self.user_b
            self.assertIn(self.user_b.name, form.body_html)
            self.assertNotIn(self.user_a.name, form.body_html)
            # Several changes before saving: each one replaces the previous
            form.user_id = self.user_c
            self.assertIn(self.user_c.name, form.body_html)
            self.assertNotIn(self.user_b.name, form.body_html)
            body_in_form = form.body_html
        self.assertEqual(job.body_html, body_in_form)
        self.assertEqual(job.user_id, self.user_c)
        self.assertIn(self.user_c.name, job.body_html)
        self.assertNotIn(self.user_a.name, job.body_html)
        self.assertNotIn(self.user_b.name, job.body_html)
        self.assertIn("Text written for the sponsor.", job.body_html)
