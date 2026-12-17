##############################################################################
#
#    Copyright (C) 2017 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino <ecino@compassion.ch>
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import logging

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)


class GenerateCommunicationWizard(models.TransientModel):
    _name = "partner.communication.generate.wizard"
    _inherit = "partner.communication.defaults"
    _description = "Partner Communication Generation Wizard"

    state = fields.Selection(
        [
            ("edit", "edit"),
            ("preview", "preview"),
            ("test", "test"),
            ("generation", "generation"),
        ],
        default="edit",
    )
    selection_domain = fields.Char(
        default=lambda s: f"[('id', 'in', {s.env.context.get('active_ids')})]"
    )
    partner_ids = fields.Many2many(
        "res.partner", string="Recipients", readonly=False, compute="_compute_partners"
    )
    force_language = fields.Selection("_lang_select")
    model_id = fields.Many2one(
        "partner.communication.config",
        "Template",
        domain=[("model", "=", "res.partner")],
        required=True,
    )
    send_mode = fields.Selection("_send_mode_select")
    customize_template = fields.Boolean()
    communication_ids = fields.Many2many(
        "partner.communication.job",
        "partner_communication_generation_rel",
        string="Communications",
        readonly=False,
    )
    progress = fields.Float(compute="_compute_progress")
    scheduled_date = fields.Datetime("Schedule generation")
    communication_count = fields.Integer(compute="_compute_communication_count")
    test_partner_id = fields.Many2one(
        "res.partner",
        "Send the test to",
        default=lambda s: s.env.user.partner_id,
        # The group, not the share flag, which portal users may still lack
        domain=lambda s: [
            (
                "user_ids",
                "any",
                [
                    ("active", "=", True),
                    ("groups_id", "=", s.env.ref("base.group_user").id),
                ],
            )
        ],
        help="The communication is generated for the selected partner, in their "
        "language, but its e-mail is sent to this partner only.",
    )

    ##########################################################################
    #                             FIELDS METHODS                             #
    ##########################################################################
    @api.model
    def _lang_select(self):
        languages = self.env["res.lang"].search([])
        return [(language.code, language.name) for language in languages]

    @api.model
    def _send_mode_select(self):
        return self.env["partner.communication.job"].send_mode_select()

    def _compute_progress(self):
        for wizard in self:
            if wizard.scheduled_date:
                wizard.progress = 1
            else:
                wizard.progress = float(len(wizard.communication_ids) * 100) / (
                    len(wizard.partner_ids) or 1
                )

    @api.depends("partner_ids")
    def _compute_communication_count(self):
        for wizard in self:
            wizard.communication_count = wizard._get_communication_count()

    def _get_communication_count(self):
        """Number of communications the selection generates."""
        self.ensure_one()
        return len(self.partner_ids)

    @api.constrains("scheduled_date")
    def check_eta(self):
        for wizard in self:
            if wizard.scheduled_date and wizard.scheduled_date < fields.Datetime.now():
                raise ValidationError(_("Schedule date must be in the future"))

    ##########################################################################
    #                             VIEW CALLBACKS                             #
    ##########################################################################
    @api.depends("selection_domain")
    def _compute_partners(self):
        if self.selection_domain:
            self.partner_ids = self.env["res.partner"].search(
                safe_eval(self.selection_domain)
            )

    def generate(self):
        self.state = "generation"
        if len(self.partner_ids) > 5:
            self.with_delay_sh(
                "generate_communications", channel="root.partner_communication"
            )
            return self.reload()
        else:
            self.generate_communications(async_mode=False)
            return self.close()

    def send_test(self):
        """Show the field to choose the partner receiving the test."""
        self.state = "test"
        return self.reload()

    def back_to_edit(self):
        self.state = "edit"
        return self.reload()

    def generate_test(self):
        """Generate the single communication of the selection for the test
        partner and send it by e-mail at once."""
        self.ensure_one()
        if self._get_communication_count() != 1:
            raise UserError(
                _(
                    "A test can only be sent when the selection generates a "
                    "single communication."
                )
            )
        self.scheduled_date = False
        return self.with_context(
            communication_test_partner_id=self.test_partner_id.id
        ).generate()

    def _get_action_context(self):
        """Context for the actions returned by the wizard, without the
        <view_type>_view_ref keys inherited from where the wizard was opened
        (e.g. a sponsorship list view_ref), which Odoo would otherwise apply
        to the communication views, and without the test partner."""
        return {
            key: value
            for key, value in self.env.context.items()
            if not key.endswith("_view_ref") and key != "communication_test_partner_id"
        }

    def reload(self):
        if not self.exists():
            return True
        return {
            "type": "ir.actions.act_window",
            "name": _("Generate Communications"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "context": self._get_action_context(),
            "target": "new",
        }

    def close(self):
        return {
            "type": "ir.actions.act_window",
            "name": _("Communications"),
            "res_model": "partner.communication.job",
            "domain": [("id", "in", self.communication_ids.ids)],
            "view_mode": "list,form",
            "context": self._get_action_context(),
        }

    def generate_communications(self, async_mode=True):
        """Create the communication records"""
        processed_addresses = set()
        send_mode = self.send_mode or self.model_id.send_mode
        for partner in self.partner_ids:
            address = (
                partner.email
                if "digital" in send_mode
                else f"{partner.zip} {partner.city}"
            )
            if address in processed_addresses:
                continue
            processed_addresses.add(address)
            vals = {
                "partner_id": partner.id,
                "object_ids": partner.id,
                "config_id": self.model_id.id,
            }
            if self.send_mode:
                vals.update({"send_mode": self.send_mode, "auto_send": False})
            options = {
                "force_language": self.force_language,
            }
            if async_mode or self.scheduled_date:
                self.with_delay_sh(
                    "create_communication",
                    vals,
                    options,
                    eta=self.scheduled_date,
                    channel="root.partner_communication",
                    priority=500,
                    identity_key=self._name + ".create_comm.partner." + str(partner.id),
                )
            else:
                self.create_communication(vals, options)
        return True

    @api.model
    def create_communication(self, vals, options):
        """Generate partner communication"""
        test_partner = self.env["res.partner"].browse(
            self.env.context.get("communication_test_partner_id")
        )
        if test_partner:
            return self._create_test_communication(vals, options, test_partner)
        communications = (
            self.env["partner.communication.job"]
            .with_context(skip_interaction_fetch=True)
            .create(vals)
        )
        # An inactive rule creates none, and a country module may create one per
        # office of the recipient.
        for communication in communications:
            self._finish_communication(communication, options.get("force_language"))
        return communications

    @api.model
    def _finish_communication(self, communication, force_language=False):
        """Write the text in the chosen language and link the communication to the
        wizard."""
        if force_language:
            template = communication.email_template_id.with_context(
                lang=force_language, salutation_language=force_language
            )
            new_subject = template._render_template(
                template.subject, "partner.communication.job", communication.ids
            )
            new_text = template._render_template(
                template.body_html,
                "partner.communication.job",
                communication.ids,
                engine="qweb",
                options={"post_process": True},
            )
            communication.body_html = new_text[communication.id]
            communication.subject = new_subject[communication.id]

        if self.exists():
            self.env.cr.execute(
                """
        INSERT INTO partner_communication_generation_rel
        (partner_communication_generate_wizard_id, partner_communication_job_id)
        VALUES (%s, %s)
        ON CONFLICT (partner_communication_generate_wizard_id,
            partner_communication_job_id) DO NOTHING
            """,
                (self.id, communication.id),
            )

    @api.model
    def _create_test_communication(self, vals, options, test_partner):
        """Create the communication for the real partner, so that its content
        (salutation, address, language, e-mail template) is the real one, send
        its e-mail to the test partner only, then give the communication to the
        test partner, so that the real partner never sees it.
        Only the e-mail is sent: not send(), whose overrides update the objects
        of the communication (contracts, holds...) as if the real partner had
        received it."""
        vals = dict(
            vals,
            send_mode="digital",
            auto_send=False,
            # No call to schedule before (or after) a test
            need_call=False,
        )
        communication = self.with_context(
            communication_test_partner_id=False,
            # Never merge the test in a pending communication of the partner
            same_job_search=[("id", "=", False)],
        ).create_communication(vals, options)
        # The delivery preference of the partner may remove the mode
        communication.filtered(lambda c: c.send_mode != "digital").send_mode = "digital"
        for job in communication:
            job.with_context(
                communication_test=True,
                default_email_vals={"recipient_ids": [Command.set(test_partner.ids)]},
            )._send_mail_asynchronous()
        # The content does not depend on the partner: it stays the real one
        communication.write({"partner_id": test_partner.id})
        return communication
