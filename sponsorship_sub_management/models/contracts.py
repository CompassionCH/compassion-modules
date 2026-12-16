##############################################################################
#
#    Copyright (C) 2015-2017 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: David Coninckx, Emanuel Cino
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import logging
from datetime import datetime

from dateutil.relativedelta import relativedelta

from odoo import Command, _, api, exceptions, fields, models

logger = logging.getLogger(__name__)


class RecurringContract(models.Model):
    _inherit = "recurring.contract"

    ##########################################################################
    #                                 FIELDS                                 #
    ##########################################################################
    sds_state = fields.Selection(
        [
            ("draft", "Draft"),
            ("active", "Active"),
            ("sub_waiting", "Sub waiting"),
            ("sub", "Sub"),
            ("sub_accept", "Sub Accept"),
            ("sub_reject", "Sub Reject"),
            ("no_sub", "No sub"),
            ("cancelled", "Cancelled"),
        ],
        "SDS Status",
        tracking=True,
        index=True,
        copy=False,
        default="draft",
        group_expand="_expand_sds_state",
    )
    sds_state_date = fields.Date("SDS state date", copy=False)
    cancel_gifts_on_termination = fields.Boolean(
        "Cancel pending gifts if sponsorship is terminated"
    )
    color = fields.Integer("Color Index", default=0)
    no_sub_reason = fields.Char("No sub reason")
    sds_uid = fields.Many2one(
        "res.users",
        "SDS Follower",
        copy=False,
        readonly=False,
    )
    sub_notes = fields.Text("Notes for SUB Sponsorship")
    lifecycle_ids = fields.One2many(related="child_id.lifecycle_ids", readonly=False)
    child_image = fields.Image(related="child_id.portrait", compute_sudo=False)
    user_image = fields.Image(
        related="sds_uid.image_128", max_width=128, max_height=128
    )

    ##########################################################################
    #                              ORM METHODS                               #
    ##########################################################################
    @api.model_create_multi
    def create(self, vals_list):
        """Push parent contract in SUB state."""
        contracts = super().create(vals_list)
        contracts.mapped("parent_id")._trigger_sub()
        return contracts

    def write(self, vals):
        if "sds_state" in vals:
            vals["sds_state_date"] = fields.Datetime.now()
        if "parent_id" in vals:
            self._check_sponsorship_details()
            self._parent_id_changed(vals["parent_id"])

        return super().write(vals)

    def unlink(self):
        """Put parent in SUB Reject."""
        is_sub = self.filtered(lambda s: s.parent_id.sds_state == "sub")
        to_remove = self
        for sub in is_sub:
            if sub.child_id:
                to_remove -= sub
                sub.parent_id.action_sub_reject()
            else:
                sub.parent_id._check_need_sub()
        # Unlink is already called in action_sub_reject
        return super(RecurringContract, to_remove).unlink()

    ##########################################################################
    #                             VIEW CALLBACKS                             #
    ##########################################################################
    @api.onchange("partner_id")
    def on_change_partner_id(self):
        """Find parent sponsorship if any is sub_waiting."""
        res = super().on_change_partner_id()

        if "S" in self.type:
            origin_id = (
                self.env["recurring.contract.origin"]
                .search([("type", "=", "sub")], limit=1)
                .id
            )
            correspondent_id = self.correspondent_id.id
            parent_id = self._define_parent_id(correspondent_id)

            if parent_id and self.state == "draft":
                self.parent_id = parent_id
                self.origin_id = origin_id
        return res

    @api.onchange("child_id")
    def onchange_child_check_sub(self):
        """Put back in SUB state if needed."""
        self.parent_id._trigger_sub()

    def switch_contract_view(self):
        # The button gives the view to open in form_view_ref. Use it for this
        # action only: kept in the context, it would also be applied to the
        # wizards opened from the new view (ex: Force activation), which crash.
        # The web client merges the button context back into the action, so
        # the keys must be reset, not removed.
        view = self.env.ref(
            self.env.context.get("form_view_ref") or "", raise_if_not_found=False
        )
        context = {
            key: False if key.endswith("_view_ref") else value
            for key, value in self.env.context.items()
        }
        return {
            "view_mode": "form",
            "views": [(view.id if view else False, "form")],
            "res_model": self._name,
            "type": "ir.actions.act_window",
            "target": "current",
            "res_id": self.ids[0],
            "context": context,
        }

    def action_no_sub(self):
        return self.with_context(default_state="no_sub").sub_wizard()

    def action_sub(self):
        return self.with_context(default_state="sub").sub_wizard()

    def action_sub_reject(self):
        sub_reject = self.env.ref("sponsorship_compassion.end_reason_subreject")
        for contract in self:
            contract.partner_id.message_post(
                subject=_("%s - SUB Reject") % contract.child_code,
                body=_("The sponsor doesn't want a new child."),
            )
            sub = contract.sub_sponsorship_id
            if sub and sub.state == "draft":
                super(RecurringContract, sub).unlink()
            elif sub:
                self.env["end.contract.wizard"].create(
                    {
                        "contract_ids": [Command.link(sub.id)],
                        "end_reason_id": sub_reject.id,
                    }
                ).end_contract()
        return self.write({"sds_state": "sub_reject"})

    def sub_wizard(self):
        sub_model = "sds.subsponsorship.wizard"
        wizard_id = self.env[sub_model].create({}).id
        return {
            "type": "ir.actions.act_window",
            "view_mode": "form",
            "res_model": sub_model,
            "target": "new",
            "res_id": wizard_id,
        }

    # KANBAN GROUP METHODS
    ######################
    @api.model
    def _expand_sds_state(self, *args):
        # This returns the stages always present in Kanban view
        return ["sub_waiting", "sub", "sub_accept", "sub_reject", "no_sub"]

    @api.model
    def _read_group_fill_results(
        self,
        domain,
        groupby,
        annoted_aggregates,
        read_group_result,
        read_group_order=None,
    ):
        result = super()._read_group_fill_results(
            domain,
            groupby,
            annoted_aggregates,
            read_group_result,
            read_group_order,
        )

        if groupby == "sds_state":
            for group in result:
                # Create domain based on groupby & sds
                group_value = group.get(groupby)
                group_domain = [
                    (groupby, "=", group_value if group_value else False)
                ] + domain

                sponsorships = self.search_count(group_domain)

                group["__fold"] = (
                    group["sds_state"] not in self._expand_sds_state()
                    or not sponsorships
                )

        return result

    ##########################################################################
    #                            WORKFLOW METHODS                            #
    ##########################################################################
    def contract_waiting(self):
        """Make contract SDS status in active mode."""
        to_transition = self.filtered(lambda s: s.sds_state == "draft")
        if to_transition:
            to_transition.write(
                {"sds_state": "active", "sds_state_date": fields.Date.today()}
            )
        return super().contract_waiting()

    def _contract_cancelled(self, vals):
        """Change SDS Follower"""
        res = super()._contract_cancelled(vals)
        self._check_need_sub()
        return res

    def _contract_terminated(self, vals):
        """Change SDS Follower"""
        res = super()._contract_terminated(vals)
        self._check_need_sub()
        return res

    def contract_active(self):
        """Change color of parent Sponsorship."""
        res = super().contract_active()
        for sub in self.filtered(lambda s: s.parent_id.sds_state == "sub"):
            sub.parent_id.color = 10  # Green
        return res

    def check_sub_state(self):
        """Called from base_action_rule to verify subs."""
        for sponsorship in self:
            if sponsorship.sub_sponsorship_id.state == "active":
                sponsorship.sds_state = "sub_accept"
            else:
                sponsorship.sds_state = "sub_reject"

    ##########################################################################
    #                             PRIVATE METHODS                            #
    ##########################################################################
    def _check_need_sub(self):
        """Called when a contract is terminated, update the sds states."""
        departure = self.env.ref("sponsorship_compassion.end_reason_depart")
        child_exchange = self.env.ref(
            "sponsorship_compassion.end_reason_child_exchange"
        )
        for contract in self.filtered("child_id"):
            sds_user = (
                self.env["sds.sub.followers"]
                .search(
                    [
                        "|",
                        ("res_lang_id.code", "like", contract.correspondent_id.lang),
                        ("res_lang_id", "=", False),
                    ],
                    limit=1,
                )
                .user_id
            )
            if contract.end_reason_id == departure:
                # When a departure comes for a sub sponsorship, we consider
                # the sub proposal as accepted.
                if contract.parent_id.sds_state == "sub":
                    contract.parent_id.write({"sds_state": "sub_accept", "color": 10})
                vals = {
                    "sds_state": "sub_waiting",
                    "sds_uid": sds_user,
                    "color": 3,  # Yellow
                }
            else:
                if (
                    contract.parent_id.sds_state == "sub"
                    and contract.end_reason_id != child_exchange
                ):
                    # This is as subreject
                    contract.parent_id.write({"sds_state": "sub_reject", "color": 1})
                elif (
                    contract.parent_id.sds_state == "sub"
                    and contract.end_reason_id == child_exchange
                ):
                    # Remove parent to allow a new subsponsorship
                    contract.with_context(allow_removing_sub=True).parent_id = False
                vals = {"sds_state": "cancelled", "color": 8}
            # Avoid updating contracts already marked as no sub
            if contract.sds_state != "no_sub":
                contract.write(vals)

    def _define_parent_id(self, correspondent_id):
        same_partner_contracts = self.search(
            [
                ("correspondent_id", "=", correspondent_id),
                ("sds_state", "=", "sub_waiting"),
            ]
        )
        for same_partner_contract in same_partner_contracts:
            if not self.search_count([("parent_id", "=", same_partner_contract.id)]):
                return same_partner_contract.id
        return False

    def _parent_id_changed(self, parent_id):
        """If contract parent is sub_waiting, mark the sub."""
        for contract in self:
            if "S" in contract.type:
                if contract.parent_id and not self.env.context.get(
                    "allow_removing_sub"
                ):
                    raise exceptions.UserError(
                        _("You cannot change the sub sponsorship.")
                    )
                parent = self.browse(parent_id)
                parent._trigger_sub()

    def _trigger_sub(self):
        """Triggers the transition to SUB state if the sponsorship is in
        valid state (either sub waiting or no sub since less than 50 days)
        """
        limit = datetime.now() - relativedelta(days=50)
        valid_sub = self.filtered(
            lambda s: s.sds_state == "sub_waiting"
            or (s.sds_state in ["sub_reject", "no_sub"] and s.end_date >= limit)
        )
        valid_sub.write({"sds_state": "sub", "color": 1})  # Red until sub is active
