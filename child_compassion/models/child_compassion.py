##############################################################################
#
#    Copyright (C) 2014-2017 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino, Cyril Sester
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import logging
import traceback
from datetime import date
from urllib.parse import urlencode

import pyqrcode
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.message_center_compassion.tools.onramp_connector import OnrampConnector

from .compassion_hold import HoldType

logger = logging.getLogger(__name__)


class CompassionChild(models.Model):
    """A sponsored child"""

    _name = "compassion.child"
    _rec_name = "local_id"
    _inherit = [
        "compassion.generic.child",
        "mail.thread",
        "mail.activity.mixin",
        "translatable.model",
    ]
    _description = "Sponsored Child"
    _order = "local_id asc,date desc"

    ##########################################################################
    #                                 FIELDS                                 #
    ##########################################################################
    # General Information
    #####################
    local_id = fields.Char(tracking=True)
    code = fields.Char(help="Old child reference")
    compass_id = fields.Char("Compass ID")
    estimated_birthdate = fields.Boolean(readonly=True)
    cognitive_age_group = fields.Char(readonly=True)
    cdsp_type = fields.Selection(
        [("Home Based", "Home based"), ("Center Based", "Center based")],
        tracking=True,
        readonly=True,
    )
    last_review_date = fields.Date(tracking=True, readonly=True)
    last_photo_date = fields.Date()
    date = fields.Datetime("Allocation date")
    completion_date = fields.Date(readonly=True)
    completion_date_change_reason = fields.Char(readonly=True)
    state = fields.Selection(
        [
            ("W", "Waiting Hold"),
            ("N", "Consigned"),
            ("P", "Sponsored"),
            ("F", "Departed"),
            ("R", "Released"),
        ],
        readonly=True,
        required=True,
        tracking=True,
        default="W",
        index=True,
    )
    is_available = fields.Boolean(compute="_compute_available")
    sponsor_id = fields.Many2one("res.partner", "Sponsor", tracking=True, readonly=True)
    partner_id = fields.Many2one(
        "res.partner", string="Partner", related="sponsor_id", readonly=False
    )
    sponsor_ref = fields.Char("Sponsor reference", related="sponsor_id.ref")
    has_been_sponsored = fields.Boolean()
    exit_reason = fields.Char(compute="_compute_exit_reason")
    non_latin_name = fields.Char()
    birthday_dm = fields.Char("Birthday", compute="_compute_birthday_month", store=True)
    birthday_month = fields.Selection(
        compute="_compute_birthday_month", selection="_get_months", store=True
    )

    # Hold Information
    ##################
    hold_id = fields.Many2one("compassion.hold", "Hold", readonly=True)
    hold_type = fields.Selection(related="hold_id.type", string="Hold type")
    hold_channel = fields.Selection(related="hold_id.channel")
    hold_owner = fields.Many2one(related="hold_id.primary_owner", readonly=False)
    hold_ambassador = fields.Many2one(related="hold_id.ambassador", readonly=False)
    hold_expiration = fields.Datetime(
        related="hold_id.expiration_date", string="Hold expiration"
    )

    # Participant Favorites
    #######################
    hobby_ids = fields.Many2many("child.hobby", string="Hobbies", readonly=True)
    duty_ids = fields.Many2many(
        "child.household.duty", string="Household duties", readonly=True
    )
    project_activity_ids = fields.Many2many(
        "child.project.activity",
        string="Project activities",
        readonly=True,
    )
    subject_ids = fields.Many2many(
        "child.school.subject", string="School subjects", readonly=True
    )

    # Education information
    #######################
    education_level = fields.Selection(
        [
            ("Not Enrolled", "Not Enrolled"),
            ("Preschool", "preschool"),
            ("Primary", "primary school"),
            ("Secondary", "secondary school"),
            ("Highschool", "high school"),
            ("University Graduate", "university"),
        ],
        compute="_compute_education_level",
        store=True,
    )
    local_grade_level = fields.Char(readonly=True)
    us_grade_level = fields.Char(readonly=True)
    academic_performance = fields.Selection(
        [
            ("Above Average", "Above average"),
            ("Average", "Average"),
            ("Below Average", "Below average"),
            ("Not Available", ""),
        ],
        readonly=True,
    )
    vocational_training_id = fields.Many2one("child.vocational.training", readonly=True)
    vocational_training_status = fields.Selection(
        [
            ("In Progress", "In progress"),
            ("Completed", "Completed"),
            ("Not Completed", "Not Completed"),
            ("On Hold", "On hold"),
        ],
        readonly=True,
    )
    vocational_training_type = fields.Selection(
        [
            ("formal", "Formal Vocational Training"),
            ("non-formal", "Non-Formal Vocational Training"),
        ],
        readonly=True,
    )
    vocational_training_performance = fields.Selection(
        [
            ("Above Average", "Above average"),
            ("Average", "Average"),
            ("Below Average", "Below average"),
            ("Not Available", ""),
        ],
        readonly=True,
    )
    university_year = fields.Integer(readonly=True)
    major_course_study_id = fields.Many2one("child.major.course.study", readonly=True)
    not_enrolled_reason = fields.Char(readonly=True, translate=True)

    # Spiritual information
    #######################
    christian_activity_ids = fields.Many2many(
        "child.christian.activity", string="Christian activities", readonly=True
    )

    # Medical information
    #####################
    weight = fields.Char(readonly=True)
    height = fields.Char(readonly=True)
    physical_disability_ids = fields.Many2many(
        "child.physical.disability", string="Physical disabilities", readonly=True
    )
    chronic_illness_ids = fields.Many2many(
        "child.chronic.illness", string="Chronic illnesses", readonly=True
    )

    # Case Studies
    ##############
    lifecycle_ids = fields.One2many(
        "compassion.child.ble", "child_id", "Lifecycle events", readonly=True
    )
    assessment_ids = fields.One2many(
        "compassion.child.cdpr", "child_id", "Assessments", readonly=True
    )
    note_ids = fields.One2many(
        "compassion.child.note", "child_id", "Notes", readonly=True
    )
    revised_value_ids = fields.One2many(
        "compassion.major.revision", "child_id", "Major revisions", readonly=True
    )
    pictures_ids = fields.One2many(
        "compassion.child.pictures",
        "child_id",
        "Child pictures",
        tracking=True,
        readonly=False,
    )
    household_id = fields.Many2one("compassion.household", "Household", readonly=True)
    portrait = fields.Image(compute="_compute_portrait")
    avatar_128 = fields.Image(
        related="portrait", compute_sudo=False, max_width=128, max_height=128
    )
    fullshot = fields.Image(compute="_compute_fullshot")
    child_disaster_impact_ids = fields.One2many(
        "child.disaster.impact", "child_id", "Child Disaster Impact", readonly=True
    )
    is_special_needs = fields.Boolean()

    # Descriptions
    ##############
    description_en = fields.Html("English description", readonly=True)

    gmc_term_review_count = fields.Integer(
        "Terms to review", compute="_compute_gmc_term_review_count"
    )
    description_left = fields.Html(compute="_compute_description")
    description_right = fields.Html(compute="_compute_description")

    # Just for migration
    delegated_comment = fields.Text()

    qr_code_data = fields.Binary(
        compute="_compute_qr_code", help="QR code for sponsoring the child"
    )

    _sql_constraints = [
        ("compass_id", "unique(compass_id)", "The child already exists in database."),
        ("global_id", "unique(global_id)", "The child already exists in database."),
        (
            "birthdate",
            "check(birthdate <= CURRENT_DATE)",
            "The birthdate can't be in the future",
        ),
    ]

    @property
    def translated_fields(self):
        return [
            "hobby_ids.value",
            "christian_activity_ids.value",
            "project_activity_ids.value",
            "duty_ids.value",
            "subject_ids.value",
            "chronic_illness_ids.value",
            "physical_disability_ids.value",
            "correspondence_language_id.name",
            "education_level",
            "vocational_training_id.value",
            "academic_performance",
            "major_course_study_id.value",
            "gender",
            "household_id.member_ids.role",
        ]

    ##########################################################################
    #                             FIELDS METHODS                             #
    ##########################################################################
    def _compute_description(self):
        lang_map = self.env["compassion.child.description"]._supported_languages()

        for child in self:
            lang = self.env.lang or "en_US"
            description = getattr(child, lang_map.get(lang), "")
            child.description_left = description
            child.description_right = (
                False  # Could be used to split the description inside the childpack
            )

    def _compute_gmc_term_review_count(self):
        term_obj = self.env["compassion.gmc.term"]
        for child in self:
            child.gmc_term_review_count = term_obj._get_owner_review_count(child)

    def _compute_available(self):
        for child in self:
            child.is_available = child.state in self._available_states()

    def _profile_picture(self):
        """Staff see the child on related records even without child access."""
        self.ensure_one()
        child = self if self.env.user.share else self.sudo()
        return child.pictures_ids.sorted()[:1]

    @api.depends_context("uid")
    @api.depends("pictures_ids.date", "pictures_ids.headshot")
    def _compute_portrait(self):
        for child in self:
            child.portrait = child._profile_picture().headshot

    @api.depends_context("uid")
    @api.depends("pictures_ids.date", "pictures_ids.fullshot")
    def _compute_fullshot(self):
        for child in self:
            child.fullshot = child._profile_picture().fullshot

    @api.depends_context("qr_utm_medium", "qr_utm_source", "qr_utm_campaign")
    def _compute_qr_code(self):
        """QR code linking to the child's online sponsorship page.

        UTMs can be overridden through the context keys ``qr_utm_medium``,
        ``qr_utm_source`` and ``qr_utm_campaign``.
        """
        utm_params = {
            "utm_medium": self.env.context.get("qr_utm_medium") or "childpack_qr",
            "utm_source": self.env.context.get("qr_utm_source") or "hold_campaign",
        }
        utm_campaign = self.env.context.get("qr_utm_campaign")
        if utm_campaign:
            utm_params["utm_campaign"] = utm_campaign
        query = urlencode(utm_params)
        for child in self:
            base_url = child.get_base_url().rstrip("/")
            url = f"{base_url}/my2/new-sponsorship/{child.id}?{query}"
            qr = pyqrcode.create(url)
            child.qr_code_data = qr.png_as_base64_str(15, (0, 84, 166))

    @api.model
    def _available_states(self):
        return ["N"]

    def _compute_exit_reason(self):
        for child in self:
            exit_details = child.lifecycle_ids.with_context(lang="en_US").filtered(
                lambda lifecycle: lifecycle.type in ("Planned Exit", "Unplanned Exit")
            )
            if exit_details:
                child.exit_reason = exit_details[0].request_reason
            else:
                child.exit_reason = False

    @api.model
    def _get_months(self):
        return self.env["connect.month"].get_months_selection()[12:]

    @api.depends("birthdate")
    def _compute_birthday_month(self):
        for child in self.filtered("birthdate"):
            child.birthday_month = child.with_context(lang="en_US").get_date(
                "birthdate", "MMMM"
            )
            child.birthday_dm = child.get_date("birthdate", "MM-dd")

    @api.constrains("state")
    def check_state(self):
        # child state vs hold type validity mapping
        consignment_holds = [
            HoldType.CONSIGNMENT_HOLD.value,
            HoldType.E_COMMERCE_HOLD.value,
        ]
        no_hold = [False]
        valid_states = {
            "W": no_hold,
            "I": consignment_holds,
            "N": consignment_holds
            + [
                HoldType.CHANGE_COMMITMENT_HOLD.value,
                HoldType.DELINQUENT_HOLD.value,
                HoldType.REINSTATEMENT_HOLD.value,
                HoldType.RESERVATION_HOLD.value,
                HoldType.SPONSOR_CANCEL_HOLD.value,
                HoldType.SUB_CHILD_HOLD.value,
                HoldType.NO_MONEY_HOLD.value,
            ],
            "P": no_hold
            + [HoldType.NO_MONEY_HOLD.value, HoldType.SUB_CHILD_HOLD.value],
            "F": no_hold,
            "R": no_hold,
        }
        for child in self.filtered("hold_id"):
            if child.hold_type not in valid_states[child.state]:
                raise ValidationError(
                    _(
                        "Child %(local_id)s has invalid state %(state)s for hold "
                        "type %(hold_type)s"
                    )
                    % (child.local_id, child.state, child.hold_type)
                )

    ##########################################################################
    #                              ORM METHODS                               #
    ##########################################################################
    @api.model_create_multi
    def create(self, vals_list):
        """
        If child with global_id already exists, update it instead of creating
        a new one.
        """
        children = self.browse()
        for vals in vals_list.copy():
            global_id = vals.get("global_id")
            child = self.search([("global_id", "=", global_id)])
            if child:
                children += child
                child.write(vals)
                vals_list.remove(vals)
        children += super().create(vals_list)
        # directly fetch picture to have it before get_infos
        children.update_child_pictures()
        return children

    def unlink(self):
        holds = self.mapped("hold_id").filtered(
            lambda h: h.state == "active" and h.type != HoldType.NO_MONEY_HOLD.value
        )
        res = super().unlink()
        holds.release_hold()
        return res

    ##########################################################################
    #                             PUBLIC METHODS                             #
    ##########################################################################
    def details_answer(self, vals):
        """Called when receiving the answer of GetDetails message."""
        self.ensure_one()
        self.write(vals)
        self._schedule_gmc_term_fetch()
        self.env["compassion.child.description"].create({"child_id": self.id})
        self.update_child_pictures()
        return True

    @api.model
    def major_revision(self, commkit_data):
        """Called when a MajorRevision Kit is received."""
        child_ids = list()
        for child_data in commkit_data.get(
            "BeneficiaryMajorRevisionList", [commkit_data]
        ):
            global_id = child_data.get("Beneficiary_GlobalID")
            child = self.search([("global_id", "=", global_id)])
            if child:
                child_ids.append(child.id)
                child._major_revision(self.json_to_data(child_data))
        return child_ids

    @api.model
    def new_kit(self, commkit_data):
        """New child kit is received."""
        children = self
        for child_data in commkit_data.get("BeneficiaryResponseList", [commkit_data]):
            global_id = child_data.get("Beneficiary_GlobalID")
            child = self.search([("global_id", "=", global_id)])
            if child:
                children += child
                child.write(self.json_to_data(child_data))
        children._schedule_gmc_term_fetch()
        children.update_child_pictures()
        return children.ids

    @api.depends("us_grade_level")
    def _compute_education_level(self):
        """
        Takes the US Grade level field and converts to the education level
        which is used in child descriptions.
        """
        grade_mapping = {
            "P": "Preschool",
            "K": "Preschool",
            "1": "Primary",
            "2": "Primary",
            "3": "Primary",
            "4": "Primary",
            "5": "Primary",
            "6": "Primary",
            "7": "Secondary",
            "8": "Secondary",
            "9": "Secondary",
            "10": "Highschool",
            "11": "Highschool",
            "12": "Highschool",
            "University Level 1": "University Graduate",
            "University Level 2": "University Graduate",
            "University Level 3": "University Graduate",
            "University Level 4": "University Graduate",
            "University Level 5": "University Graduate",
        }
        for child in self:
            child.education_level = grade_mapping.get(
                child.us_grade_level, "Not Enrolled"
            )

    def get_number(self):
        """Returns a string telling how many children are in the recordset."""
        number_dict = {
            1: _("one"),
            2: _("two"),
            3: _("three"),
            4: _("four"),
            5: _("five"),
            6: _("six"),
            7: _("seven"),
            8: _("eight"),
            9: _("nine"),
            10: _("ten"),
        }
        return number_dict.get(len(self), str(len(self))) + " " + self.get("child")

    def fetch_translations(self):
        """
        Contact GMC service in all installed languages in order to fetch all
        terms used in child description.
        """
        # The terms are shared and written with sudo: only their reviewers
        # may ask GMC for them
        term_obj = self.env["compassion.gmc.term"]
        term_obj.check_access("write")
        translated = self._fetch_gmc_term_translations()
        return term_obj._get_fetch_notification(translated)

    def _get_term_gmc_action(self):
        return self.env.ref("child_compassion.beneficiaries_details")

    def _get_term_job_channel(self):
        return "root.child_compassion"

    def _update_term_description(self):
        self.update_child_descriptions()

    def update_child_descriptions(self):
        self.ensure_one()
        return self.env["compassion.child.description"].create(
            {
                "child_id": self.id,
            }
        )

    def action_update_descriptions(self):
        """Generate again the descriptions of the children and of their
        projects, to show the translations of their terms.
        :return: client action telling that the descriptions were updated
        """
        for child in self:
            child._update_term_description()
        for project in self.project_id:
            project._update_term_description()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": _(
                    "The descriptions of the child and its project were updated."
                ),
                "type": "success",
            },
        }

    ##########################################################################
    #                             VIEW CALLBACKS                             #
    ##########################################################################
    def get_infos(self):
        """Get the most recent case study, basic information, updates
        portrait picture and creates the project if it doesn't exist.
        """
        action_id = self.env.ref("child_compassion.beneficiaries_details").id
        vals_list = []
        for child in self:
            vals_list.append(
                {
                    "action_id": action_id,
                    "object_id": child.id,
                    "child_id": child.id,
                }
            )
        messages = self.env["gmc.message"].create(vals_list)
        if "failure" in messages.mapped("state"):
            raise UserError(" ".join(messages.mapped("failure_reason")))
        return True

    def update_child_pictures(self):
        """
        Check if there is a new picture if all conditions are satisfied:
        - At least two pictures
        - Difference between two last pictures is at least 6 months
        - Last picture is no older than 6 months
        """
        for child in self:
            # last_picture return false is there is no new pictures
            if child._get_last_pictures():
                child._check_new_photo()

    def _check_new_photo(self):
        """Call new_photo() for the children whose last picture is a new one,
        without fetching any picture (see update_child_pictures).
        """
        today = date.today()
        for child in self.filtered(lambda c: len(c.pictures_ids) > 1):
            pictures = child.pictures_ids.sorted()
            last_photo = pictures[1].date
            new_photo = pictures[0].date
            diff_pic = relativedelta(new_photo, last_photo)
            diff_today = relativedelta(today, new_photo)

            if (
                (diff_pic.months >= 6 or diff_pic.years > 0)
                and (diff_today.months <= 6 and diff_today.years == 0)
                and not pictures[0].funct_new_photo_called
            ):
                child.new_photo()
                pictures[0].funct_new_photo_called = True

    # Lifecycle methods
    ###################
    def new_photo(self):
        """
        Hook for doing something when a new photo is attached to the child.
        """
        pass

    def get_lifecycle_event(self):
        onramp = OnrampConnector(self.env)
        endpoint = "beneficiaries/{}/kits/beneficiarylifecycleeventkit"
        lifecylcle_ids = list()
        for child in self:
            result = onramp.send_message(endpoint.format(child.global_id), "GET")
            if "BeneficiaryLifecycleEventList" in result.get("content", {}):
                lifecylcle_ids.extend(
                    self.env["compassion.child.ble"].process_commkit(result["content"])
                )
        return lifecylcle_ids

    ##########################################################################
    #                            WORKFLOW METHODS                            #
    ##########################################################################
    def child_waiting_hold(self):
        """Called on child creation."""
        if self.mapped("hold_id"):
            local_ids = self.filtered("hold_id").mapped("local_id")
            raise UserError(
                _("Children %s have a hold that should not be removed.")
                % ",".join(local_ids)
            )
        self.write({"state": "W", "sponsor_id": False})
        return True

    def child_consigned(self, hold_id):
        """Called on child allocation."""
        self.write({"state": "N", "hold_id": hold_id, "date": fields.Datetime.now()})
        self.get_infos()
        return True

    def child_sponsored(self, sponsor_id):
        self.ensure_one()
        if self.state in ("W", "F", "R"):
            raise UserError(
                _("[%s] This child has not a valid hold and cannot be sponsored.")
                % self.local_id
            )
        hold = self.hold_id
        if hold.type != HoldType.SUB_CHILD_HOLD.value:
            hold.write(
                {
                    "type": HoldType.NO_MONEY_HOLD.value,
                    "expiration_date": hold.get_default_hold_expiration(
                        HoldType.NO_MONEY_HOLD
                    ),
                }
            )
        return self.write(
            {"state": "P", "has_been_sponsored": True, "sponsor_id": sponsor_id}
        )

    def child_unsponsored(self):
        for child in self:
            values = {"sponsor_id": False}
            update_hold = False
            if child.hold_id.type == HoldType.NO_MONEY_HOLD.value:
                update_hold = True
                values["state"] = "N"
            else:
                values["state"] = "N" if child.hold_id else "R"
            child.write(values)
            if update_hold:
                try:
                    expiration_date = child.hold_id.get_default_hold_expiration(
                        HoldType.CONSIGNMENT_HOLD
                    )
                    child.hold_id.write(
                        {
                            "type": HoldType.CONSIGNMENT_HOLD.value,
                            "expiration_date": expiration_date,
                        }
                    )
                except UserError:
                    # If the hold cannot be changed it means it's no more valid
                    child.env.clear()
                    child.hold_id = False
                    self.env.clear()

        # Retrieve livecycle events to have the info when setting up a new sponsorship
        self.get_lifecycle_event()
        return True

    def child_released(self, state="R"):
        """Is called when a child is released to the global childpool."""
        to_release = self
        for child in self.filtered("hold_id"):
            if child.hold_id.state == "active":
                logger.warning(
                    "Trying to release a child that has active hold: %s %s",
                    child.local_id,
                    "".join(traceback.format_stack()),
                )
                to_release -= child
        to_release.write({"sponsor_id": False, "state": state, "hold_id": False})
        # Check if it was a depart and retrieve lifecycle event
        if not self.env.context.get("lifecycle_event"):
            to_release.get_lifecycle_event()
        return True

    def child_departed(self):
        """Is called when a child is departed."""
        return self.child_released(state="F")

    ##########################################################################
    #                             PRIVATE METHODS                            #
    ##########################################################################

    def _get_last_pictures(self):
        self.ensure_one()
        pictures_obj = self.env["compassion.child.pictures"]
        if not self.image_url:
            return pictures_obj
        existing = self.pictures_ids
        pictures = pictures_obj.create(
            {"child_id": self.id, "image_url": self.image_url}
        )
        if pictures and pictures not in existing:
            # Add a note in child
            self.message_post(
                body=_("The picture has been updated."),
                subject=_("Picture update"),
            )

        return pictures

    def _major_revision(self, vals):
        """Private method when a major revision is received for a child.
        :param vals: Record values received from connect
        """
        self.ensure_one()
        # First write revised values, then everything else
        self.write({"revised_value_ids": vals.pop("revised_value_ids")})
        self.write(vals)
        self.get_infos()

    @api.model
    def json_to_data(self, json, mapping_name=None):
        # We only have one field for Vocational Training and we derive the type.
        if not isinstance(json, list):
            json = [json]
        for vals in json:
            formal_training = vals.pop("TrainingCourseofStudyFormalVoc", None)
            non_formal_training = vals.pop("TrainingCourseofStudyNonFormal", None)
            vals["VocationalTrainingCourse"] = (
                formal_training
                or non_formal_training
                or vals.pop("VocationalTrainingType_Name", None)
            )
            if formal_training:
                vals.update(
                    {
                        "VocationalTrainingType": "formal",
                        "VocationalTrainingStatus": vals.pop(
                            "StatusFormalVocational", None
                        ),
                        "VocationalTrainingPerformance": vals.pop(
                            "PerformanceFormalVocational", None
                        ),
                    }
                )
            elif non_formal_training:
                vals.update(
                    {
                        "VocationalTrainingType": "non-formal",
                        "VocationalTrainingStatus": vals.pop(
                            "StatusNonFormalVocational", None
                        ),
                        "VocationalTrainingPerformance": vals.pop(
                            "PerformanceNonFormalVocational", None
                        ),
                    }
                )
        return super().json_to_data(json, mapping_name)
