##############################################################################
#
#    Copyright (C) 2014 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino <ecino@compassion.ch>
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import logging
import math
from datetime import datetime, timedelta

from odoo import _, api, exceptions, fields, models
from odoo.exceptions import ValidationError
from odoo.osv import expression
from odoo.tools import html2plaintext
from odoo.tools.misc import clean_context

_logger = logging.getLogger(__name__)

# Types of the peer-to-peer fundraising events: the event is a campaign, each
# fundraiser a source
PEER_TO_PEER_TYPES = ("crowdfunding", "sport")


class EventCompassion(models.Model):
    """A Compassion event."""

    _name = "crm.event.compassion"
    _description = "Compassion event"
    _order = "start_date desc"

    _inherit = ["mail.thread", "mail.activity.mixin"]

    ##########################################################################
    #                                 FIELDS                                 #
    ##########################################################################
    name = fields.Char(required=True, tracking=True)
    full_name = fields.Char(compute="_compute_full_name")
    type = fields.Selection(
        "get_event_types",
        required=True,
        tracking=True,
    )
    start_date = fields.Datetime(required=True)
    year = fields.Char(compute="_compute_year", store=True)
    end_date = fields.Datetime(required=True)
    partner_id = fields.Many2one(
        "res.partner", "Venue", tracking=True, readonly=False, check_company=True
    )
    zip_id = fields.Many2one("res.city.zip", "Address", readonly=False)
    street = fields.Char()
    user_id = fields.Many2one(
        "res.users",
        "Responsible",
        tracking=True,
        readonly=False,
        check_company=True,
        default=lambda self: self.env.user.id,
    )
    communication_config_id = fields.Many2one(
        "partner.communication.config",
        "Thank You Template",
        domain=[("model", "=", "account.move.line")],
    )
    ambassador_config_id = fields.Many2one(
        "partner.communication.config",
        "Ambassador Receipt Template",
        help="Template used to generate receipts for ambassadors",
        domain=[("model", "=", "account.move.line")],
    )
    ambassador_sponsorship_config_id = fields.Many2one(
        "partner.communication.config",
        "Ambassador Sponsorship Notification",
        help="Template used to generate sponsorship notifications for ambassadors",
        domain=[("model", "=", "recurring.contract")],
    )
    hold_ids = fields.One2many("compassion.hold", "event_id", readonly=True)
    allocate_child_ids = fields.One2many(
        "compassion.child",
        compute="_compute_allocate_children",
        string="Allocated children",
        readonly=False,
    )
    effective_allocated = fields.Integer(compute="_compute_allocate_children")
    staff_ids = fields.Many2many(
        "res.partner",
        "partners_to_staff_event",
        "event_id",
        "partner_id",
        "Staff",
        tracking=True,
        readonly=False,
    )
    user_ids = fields.Many2many(
        "res.users",
        compute="_compute_users",
        tracking=True,
        readonly=False,
    )
    description = fields.Html()
    analytic_id = fields.Many2one(
        "account.analytic.account",
        "Analytic Account",
        copy=False,
        readonly=False,
        check_company=True,
    )
    origin_id = fields.Many2one("recurring.contract.origin", "Origin", copy=False)
    contract_ids = fields.One2many(
        "recurring.contract", related="origin_id.contract_ids"
    )
    expense_line_ids = fields.One2many(
        "account.analytic.line",
        compute="_compute_expense_lines",
        string="Expenses",
        readonly=False,
    )
    invoice_line_ids = fields.One2many(
        "account.move.line", "event_id", readonly=True, check_company=True
    )
    income_line_ids = fields.One2many(
        "account.move.line",
        compute="_compute_income_lines",
        string="Income",
        readonly=False,
    )
    total_expense = fields.Float(compute="_compute_expense", readonly=True, store=True)
    total_income = fields.Float(compute="_compute_income", readonly=True, store=True)
    balance = fields.Float(
        "Profit/Loss", compute="_compute_balance", readonly=True, store=True
    )
    currency_id = fields.Many2one("res.currency", related="analytic_id.currency_id")
    number_allocate_children = fields.Integer(
        "Number of children to allocate",
        tracking=True,
        required=True,
        default=0,
    )
    audience_number = fields.Integer(
        string="Audience number",
        tracking=True,
        default=0,
        help="Actual number of attendees present at the event.",
    )
    planned_sponsorships = fields.Integer(
        "Expected sponsorships", tracking=True, required=True, default=0
    )
    lead_ids = fields.Many2many(
        "crm.lead",
        string="Opportunities",
        tracking=True,
        copy=True,
    )
    won_sponsorships = fields.Integer(related="origin_id.won_sponsorships", store=True)
    conversion_rate = fields.Float(related="origin_id.conversion_rate", store=True)
    calendar_event_id = fields.Many2one("calendar.event", readonly=False)
    hold_start_date = fields.Date(required=True)
    hold_end_date = fields.Date()
    campaign_id = fields.Many2one(
        "utm.campaign",
        "Campaign",
        readonly=False,
        copy=False,
        index="btree_not_null",
        help="The fundraising action the event belongs to. A peer-to-peer "
        "fundraising event (crowdfunding, sport) is its own campaign.",
    )
    source_id = fields.Many2one(
        "utm.source",
        "Source",
        copy=False,
        index="btree_not_null",
        help="The event as the occasion that brought the sponsorships. A "
        "peer-to-peer fundraising event has one source per fundraiser instead.",
    )

    # Multi-company
    company_id = fields.Many2one(
        "res.company",
        "Company",
        required=True,
        index=True,
        default=lambda self: self.env.company,
        readonly=False,
    )
    country_id = fields.Many2one("res.country", "Country", readonly=False)

    ##########################################################################
    #                             FIELDS METHODS                             #
    ##########################################################################
    def _compute_expense_lines(self):
        # analytic_id.line_ids is empty without analytic_plan_id in the context:
        # search the column of the account's plan, as its balance in Odoo does.
        line_obj = self.env["account.analytic.line"]
        for event in self:
            account = event.analytic_id
            expenses = line_obj
            if account:
                expenses = line_obj.search(
                    [
                        (account.plan_id._column_name(), "=", account.id),
                        ("amount", "<", 0.0),
                    ]
                )
            event.expense_line_ids = expenses

    def _invoice_income_domain(self):
        """Paid customer invoice lines of the events, without sponsorship."""
        return [
            ("event_id", "in", self._origin.ids),
            ("payment_state", "=", "paid"),
            ("contract_id", "=", False),
            ("move_id.move_type", "=", "out_invoice"),
        ]

    def _bank_income_domain(self):
        """Lines of the events booked on an income account directly from a bank
        statement line, without invoice nor sponsorship. The money is received,
        but such an entry never gets the paid state. A refund (debit) is left
        out: its negative analytic line already makes it an expense."""
        return [
            ("event_id", "in", self._origin.ids),
            ("contract_id", "=", False),
            ("move_id.move_type", "=", "entry"),
            ("move_id.statement_line_id", "!=", False),
            ("parent_state", "=", "posted"),
            ("account_id.account_type", "in", ("income", "income_other")),
            ("balance", "<", 0.0),
        ]

    def _income_domain(self):
        """Income of the events: paid invoices and bank lines. Searched in the
        database: an event can have thousands of invoice lines, and each invoice
        line linked to the event recomputes its income."""
        return expression.OR(
            [self._invoice_income_domain(), self._bank_income_domain()]
        )

    @api.depends(
        "invoice_line_ids",
        "invoice_line_ids.payment_state",
        "invoice_line_ids.parent_state",
        "invoice_line_ids.contract_id",
    )
    def _compute_income_lines(self):
        line_obj = self.env["account.move.line"]
        lines = line_obj.search(self._income_domain()) if self._origin else line_obj
        by_event = lines.grouped("event_id")
        for event in self:
            event.income_line_ids = by_event.get(event._origin, line_obj)

    # A dependency on analytic_id.line_ids never fires: account.analytic.line
    # triggers the recompute itself (_recompute_expenses).
    @api.depends("analytic_id")
    def _compute_expense(self):
        totals = {}
        for plan, accounts in self.analytic_id.grouped("plan_id").items():
            fname = plan._column_name()
            groups = self.env["account.analytic.line"]._read_group(
                [(fname, "in", accounts.ids), ("amount", "<", 0.0)],
                groupby=[fname],
                aggregates=["amount:sum"],
            )
            totals.update((account.id, amount) for account, amount in groups)
        for event in self:
            event.total_expense = -totals.get(event.analytic_id.id, 0.0)

    @api.depends(
        "invoice_line_ids",
        "invoice_line_ids.payment_state",
        "invoice_line_ids.parent_state",
    )
    def _compute_income(self):
        """The amount of a bank line is its balance, negative for a donation:
        it has no unit price."""
        invoiced = {}
        received = {}
        if self._origin:
            line_obj = self.env["account.move.line"]
            invoiced = dict(
                line_obj._read_group(
                    self._invoice_income_domain(),
                    groupby=["event_id"],
                    aggregates=["price_subtotal:sum"],
                )
            )
            received = dict(
                line_obj._read_group(
                    self._bank_income_domain(),
                    groupby=["event_id"],
                    aggregates=["balance:sum"],
                )
            )
        for event in self:
            origin = event._origin
            event.total_income = invoiced.get(origin, 0.0) - received.get(origin, 0.0)

    @api.depends("total_income", "total_expense")
    def _compute_balance(self):
        for event in self:
            event.balance = event.total_income - event.total_expense

    @api.depends("start_date")
    def _compute_year(self):
        for event in self:
            if event.start_date:
                event.year = str(event.start_date.year)
            else:
                event.year = False

    def _compute_full_name(self):
        for event in self:
            event.full_name = event.type.title() + " " + event.name + " " + event.year

    @api.depends("hold_ids", "hold_ids.type")
    def _compute_allocate_children(self):
        for event in self:
            children = event.hold_ids.mapped("child_id")
            event.allocate_child_ids = children
            nb_child = 0
            for child in children:
                if child.state == "N":
                    nb_child += 1
            event.effective_allocated = nb_child

    @api.constrains("hold_start_date", "start_date")
    def _check_hold_start_date(self):
        for event in self:
            if event.hold_start_date > event.start_date.date():
                raise ValidationError(
                    _("The hold start date must " "be before the event starting date !")
                )

    def compute_hold_start_date(self, start=None):
        delta = (
            self.env["res.config.settings"]
            .sudo()
            .get_param("days_allocate_before_event")
        )
        return (start if start else self.start_date.date()) - timedelta(days=delta)

    @api.depends("staff_ids")
    def _compute_users(self):
        for event in self:
            event.user_ids = event.staff_ids.mapped("user_ids").filtered(
                lambda u: not u.share
            )

    @api.model
    def get_event_types(self):
        return [
            ("stand", _("Stand")),
            ("concert", _("Concert")),
            ("presentation", _("Presentation")),
            ("meeting", _("Meeting")),
            ("sport", _("Sport event")),
            ("tour", _("Sponsor tour")),
        ]

    ##########################################################################
    #                              ORM METHODS                               #
    ##########################################################################
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            start_value = vals.get("start_date")
            start_dt = (
                (
                    fields.Datetime.from_string(start_value)
                    if isinstance(start_value, str)
                    else start_value
                )
                if start_value
                else None
            )
            event_year = str(start_dt.year if start_dt else datetime.today().year)
            event_name = vals.get("name", "0000")
            if event_name[-4:] == event_year:
                vals["name"] = event_name[:-4].rstrip()
            elif event_name[-2:] == event_year[-2:]:
                vals["name"] = event_name[:-2].rstrip()
            if not vals.get("hold_start_date") and start_dt:
                vals["hold_start_date"] = self.compute_hold_start_date(start=start_dt)

        events = super().create(vals_list)

        # The defaults of the event form (e.g. default_name given by the
        # opportunity) must not apply to the records created for the event.
        env = self.env(context=clean_context(self.env.context))
        calendar_obj = env["calendar.event"].with_context(default_start_date=None)

        for event in events.with_env(env):
            event.with_context(no_sync=True)._ensure_utm()
            plan = event._get_analytic_plan()
            analytic_id = (
                env["account.analytic.account"]
                .create(dict(event._get_analytic_vals(), plan_id=plan.id))
                .id
                if plan
                else False
            )
            origin_id = (
                env["recurring.contract.origin"]
                .create(event._get_origin_vals(analytic_id))
                .id
            )
            event.with_context(no_sync=True).write(
                {"origin_id": origin_id, "analytic_id": analytic_id}
            )
            calendar_event = calendar_obj.create(event._get_calendar_vals())
            event.with_context(no_calendar=True).calendar_event_id = calendar_event

        return events

    def write(self, vals):
        """Push values to linked objects."""
        old_names = {event: event.full_name for event in self}
        res = super().write(vals)
        if not self.env.context.get("no_sync"):
            for event in self:
                utm_before = {f: event[f] for f in ("campaign_id", "source_id")}
                if "type" in vals:
                    # A peer-to-peer event needs its campaign, another one
                    # its source
                    event.with_context(no_sync=True)._ensure_utm()
                # Update Analytic Account and Origin
                event.analytic_id.write(event._get_analytic_vals())
                event._move_analytic_to_plan()
                utm_vals = {
                    fname: event[fname].id
                    for fname in ("campaign_id", "source_id")
                    if fname in vals or event[fname] != utm_before[fname]
                }
                if utm_vals:
                    # Only administrator has write access to origins.
                    self.env["recurring.contract.origin"].sudo().search(
                        [("event_id", "=", event.id)]
                    ).write(utm_vals)
                if event.full_name != old_names[event]:
                    event._rename_utm(old_names[event])
                if "user_id" in vals and event.origin_id:
                    event.origin_id.partner_id = event.user_id.partner_id

                if "name" in vals:
                    # Only administrator has write access to origins.
                    self.env["recurring.contract.origin"].sudo().browse(
                        event.origin_id.id
                    ).write({"name": event.full_name})
                if not self.env.context.get("no_calendar"):
                    event.calendar_event_id.write(event._get_calendar_vals())

        return res

    def copy(self, default=None):
        this_year = str(datetime.now().year)
        if self.year == this_year:
            if default is None:
                default = {}
            default["name"] = self.name + " (copy)"
        return super().copy(default)

    def copy_data(self, default=None):
        """A copy of an ordinary event (e.g. another evening of a tour) stays in
        its campaign; a copy of a peer-to-peer event gets its own campaign
        (created by _ensure_utm), as each event gets its own source."""
        vals_list = super().copy_data(default)
        if "campaign_id" not in (default or {}):
            for event, vals in zip(self, vals_list, strict=True):
                if not event._is_peer_to_peer() and event.campaign_id:
                    vals["campaign_id"] = event.campaign_id.id
        return vals_list

    def unlink(self):
        """Check that the event is not linked with expenses or won
        sponsorships."""
        for event in self:
            if event.contract_ids or event.balance:
                raise exceptions.UserError(
                    _(
                        "The event is linked to expenses or sponsorships. "
                        "You cannot delete it."
                    )
                )
            else:
                if event.analytic_id:
                    event.analytic_id.unlink()
                event.origin_id.unlink()
                event.calendar_event_id.unlink()
        return super().unlink()

    ##########################################################################
    #                             PUBLIC METHODS                             #
    ##########################################################################
    @api.model
    def update_calendar_events(self):
        """Put calendar event for old events missing it."""
        events = self.with_context(no_calendar=True).search([])
        calendar_obj = self.env["calendar.event"]
        for event in events:
            calendar_vals = event._get_calendar_vals()
            if event.calendar_event_id:
                event.calendar_event_id.write(calendar_vals)
            else:
                calendar_event = calendar_obj.create(calendar_vals)
                event.calendar_event_id = calendar_event
        return True

    def force_update_won_sponsorships_count(self):
        for event in self:
            event.origin_id._compute_won_sponsorships()

    ##########################################################################
    #                             VIEW CALLBACKS                             #
    ##########################################################################
    def show_sponsorships(self):
        self.ensure_one()
        return {
            "name": _("Sponsorships"),
            "type": "ir.actions.act_window",
            "view_mode": "list,form",
            "res_model": "recurring.contract",
            "context": {
                "default_type": "S",
                "default_company_id": self.company_id.id,
                "default_origin_id": self.origin_id.id,
                "default_campaign_id": self.campaign_id.id,
                "search_default_origin_id": self.origin_id.id,
            },
        }

    def show_expenses(self):
        self.ensure_one()
        return {
            "name": _("Expenses"),
            "type": "ir.actions.act_window",
            "view_mode": "list,form",
            "res_model": "account.move.line",
            "context": {
                "expense_from_event": True,
                "search_view_ref": "crm_compassion.event_income_search",
                "list_view_ref": "crm_compassion.event_income_tree",
            },
            "domain": [("id", "in", self.expense_line_ids.mapped("move_line_id").ids)],
        }

    def show_income(self):
        self.ensure_one()
        return {
            "name": _("Income"),
            "type": "ir.actions.act_window",
            "view_mode": "list,form",
            "res_model": "account.move.line",
            "context": self.with_context(
                default_analytic_account_id=self.analytic_id.id,
                default_company_id=self.company_id.id,
                default_move_type="out_invoice",
                search_default_paid=True,
                search_view_ref="crm_compassion.event_income_search",
                list_view_ref="crm_compassion.event_income_tree",
            ).env.context,
            "domain": [
                ("id", "in", self.income_line_ids.ids),
            ],
        }

    def show_children(self):
        return {
            "name": _("Allocated Children"),
            "type": "ir.actions.act_window",
            "view_mode": "list,form",
            "res_model": "compassion.child",
            "context": self.with_context(search_default_available=1).env.context,
            "domain": [("id", "in", self.allocate_child_ids.ids)],
        }

    @api.onchange("start_date")
    def onchange_start_date(self):
        if self.start_date:
            self.hold_start_date = self.compute_hold_start_date()

    @api.onchange("end_date")
    def onchange_end_date(self):
        if self.end_date:
            days_after = self.env["res.config.settings"].get_param(
                "days_hold_after_event"
            )
            self.hold_end_date = (self.end_date + timedelta(days=days_after)).date()

    @api.onchange("partner_id")
    def onchange_partner(self):
        self.street = self.partner_id.street
        self.zip_id = self.partner_id.zip_id

    @api.onchange("type")
    def onchange_type(self):
        if self.type in ("sport", "tour") and not self.communication_config_id:
            self.communication_config_id = self.env.ref(
                "crm_compassion.config_event_standard"
            )

    def open_opportunities(self):
        """Open opportunities linked to the event."""
        self.ensure_one()
        return {
            "name": _("Opportunities"),
            "type": "ir.actions.act_window",
            "view_mode": "list,form" if len(self.lead_ids) > 1 else "form",
            "res_model": "crm.lead",
            "res_id": self.lead_ids and self.lead_ids[0].id or False,
            "domain": [("id", "in", self.lead_ids.ids)],
        }

    ##########################################################################
    #                             PRIVATE METHODS                            #
    ##########################################################################
    def _get_analytic_vals(self):
        name = self.name
        if self.zip_id.city_id:
            name += " " + self.zip_id.city_id.name
        return {
            "name": name,
            "year": self.year,
            "partner_id": self.user_id.partner_id.id,
            "event_id": self.id,
            # Its expenses are those of the event's source or campaign: their
            # button Track expenses opens this account instead of a new one
            "source_id": self.source_id.id,
            "campaign_id": self._is_peer_to_peer() and self.campaign_id.id,
        }

    def _get_analytic_plan(self):
        """Plan of the analytic account of a new event; none when its type gets
        no account. Settings (system parameters):
        - crm_compassion.analytic_event_types: types getting an account, comma
          separated (default: all);
        - crm_compassion.analytic_event_plan_id: their plan (default: Events)."""
        self.ensure_one()
        params = self.env["ir.config_parameter"].sudo()
        plan_obj = self.env["account.analytic.plan"]
        types = params.get_param("crm_compassion.analytic_event_types")
        if types and self.type not in [t.strip() for t in types.split(",")]:
            return plan_obj
        plan_id = params.get_param("crm_compassion.analytic_event_plan_id")
        plan = plan_obj.browse(int(plan_id)).exists() if plan_id else plan_obj
        return plan or self.env.ref("crm_compassion.plan_events")

    def _recompute_expenses(self):
        """Recompute the expenses after a change of analytic lines, which the
        ORM cannot trace to the events through auto_account_id."""
        self.invalidate_recordset(["expense_line_ids"])
        self.env.add_to_compute(self._fields["total_expense"], self)
        self.modified(["total_expense"])

    def _get_origin_vals(self, analytic_id):
        return {
            "type": "event",
            "event_id": self.id,
            "analytic_id": analytic_id,
            "partner_id": self.user_id.partner_id.id,
            "campaign_id": self.campaign_id.id,
            "source_id": self.source_id.id,
        }

    def action_track_expenses(self):
        """Give the event a cost account when it has none: its expenses are
        followed by the analytic accounting, its income by its UTM source."""
        self.ensure_one()
        if not self.analytic_id:
            account = self.env["account.analytic.account"]._create_cost_account(
                self.full_name,
                campaign=self.campaign_id if self._is_peer_to_peer() else None,
                source=self.source_id,
            )
            account.event_id = self
            self.with_context(no_sync=True).analytic_id = account
        return self.analytic_id._action_open()

    def _is_peer_to_peer(self):
        """Participants of a peer-to-peer fundraising event raise funds on their
        own page: the event is the campaign, each fundraiser a source."""
        return self.type in PEER_TO_PEER_TYPES

    def _ensure_utm(self):
        """A peer-to-peer fundraising event is a campaign, another event a
        source."""
        for event in self:
            if event._is_peer_to_peer():
                event._ensure_campaign()
            elif not event.source_id:
                event.source_id = self.env["utm.source"].create(
                    {"name": event.full_name, "category": "event"}
                )

    def _move_analytic_to_plan(self):
        """Accounts of events migrated from other plans move to the plan of
        their type (default: Events). Odoo refuses the move when a line of
        the account already holds another account of that plan: the account
        then stays in its plan, as in the migration."""
        for event in self:
            account = event.analytic_id
            plan = event._get_analytic_plan()
            if not account or not plan or account.plan_id == plan:
                continue
            try:
                with self.env.cr.savepoint():
                    account.plan_id = plan
            except (exceptions.UserError, exceptions.RedirectWarning) as error:
                _logger.info(
                    "Analytic account %s of event %s left in plan %s: %s",
                    account.id,
                    event.id,
                    account.plan_id.name,
                    error,
                )

    def _ensure_campaign(self):
        """A peer-to-peer fundraising event is its own campaign."""
        for event in self.filtered(lambda e: not e.campaign_id):
            event.campaign_id = self.env["utm.campaign"].create(
                {"title": event.full_name}
            )

    def _rename_utm(self, old_name):
        """The campaign and source named after the event follow its name."""
        if self.campaign_id.title == old_name:
            self.campaign_id.title = self.full_name
        if self.source_id.name == old_name:
            self.source_id.name = self.env["utm.mixin"]._get_unique_names(
                "utm.source", [self.full_name]
            )[0]

    def _get_calendar_vals(self):
        """
        Gets the calendar event values given the event
        :return: dictionary of calendar.event values
        """
        self.ensure_one()
        time_delta = self.end_date - self.start_date
        duration_in_hours = math.ceil(
            time_delta.days * 24 + time_delta.seconds / 3600.0
        )
        calendar_vals = {
            "name": self.name,
            "compassion_event_id": self.id,
            "categ_ids": [(6, 0, [self.env.ref("crm_compassion.calendar_event").id])],
            "duration": max(duration_in_hours, 3),
            "description": html2plaintext(self.description),
            "location": self.zip_id.city_id.name,
            "user_id": self.user_id.id,
            "partner_id": self.user_id.parent_id.id,
            "partner_ids": [
                (6, 0, (self.staff_ids | self.partner_id | self.user_id.partner_id).ids)
            ],
            "start": self.start_date,
            "stop": self.end_date or self.start_date,
            "allday": self.end_date and self.start_date.date() != self.end_date.date(),
        }
        return calendar_vals

    def allocate_children_action(self):
        no_money_yield = float(self.planned_sponsorships)
        yield_rate = float(self.number_allocate_children - self.planned_sponsorships)
        if self.number_allocate_children > 1:
            no_money_yield /= self.number_allocate_children
            yield_rate /= self.number_allocate_children
        expiration_date = self.end_date + timedelta(
            days=self.env["res.config.settings"].get_param("days_hold_after_event")
        )
        return {
            "name": _("Global Childpool"),
            "type": "ir.actions.act_window",
            "view_mode": "form",
            "res_model": "compassion.childpool.search",
            "target": "current",
            "context": {
                "default_take": (
                    self.number_allocate_children - self.effective_allocated
                ),
                "default_event_id": self.id,
                "default_channel": "event",
                "default_ambassador": self.user_id.partner_id.id,
                "default_source_code": self.name,
                "default_no_money_yield_rate": no_money_yield * 100,
                "default_yield_rate": yield_rate * 100,
                "default_expiration_date": expiration_date,
                "default_campaign_id": self.campaign_id.id,
            },
        }

    def allocate_children(self):
        """
        Puts children on hold for the event
        @return: Nothing
        """
        for event in self:
            context = event.allocate_children()["context"]
            childpool = (
                self.env["compassion.childpool.search"]
                .with_context(**context)
                .create({})
            )
            childpool.rich_mix()
            hold_wizard = (
                self.env["child.hold.wizard"]
                .with_context(active_id=childpool.id, active_model=childpool._name)
                .create({})
            )
            hold_wizard.send()

    ##########################################################################
    #                SUBSCRIPTION METHODS TO SUBSCRIBE STAFF                 #
    ##########################################################################
    def _message_auto_subscribe_followers(self, updated_values, default_subtype_ids):
        """Also subscribe and notify the internal users among the staff.

        Portal users are left out: they must not follow internal events.
        """
        res = super()._message_auto_subscribe_followers(
            updated_values, default_subtype_ids
        )
        if "staff_ids" in updated_values:
            users = self.mapped("user_ids").filtered(lambda u: u.active and not u.share)
            for user in users:
                res.append(
                    (
                        user.partner_id.id,
                        default_subtype_ids,
                        "mail.message_user_assigned"
                        if user != self.env.user
                        else False,
                    )
                )
        return res
