##############################################################################
#
#    Copyright (C) 2015 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino <ecino@compassion.ch>
#
#    The licence is in the file __manifest__.py
#
##############################################################################

from odoo import api, fields, models

from .event_compassion import PEER_TO_PEER_TYPES


class MoveLine(models.Model):
    """Add salespersons to invoice_lines."""

    _inherit = "account.move.line"

    user_id = fields.Many2one("res.partner", "Ambassador", readonly=False)
    event_id = fields.Many2one(
        "crm.event.compassion",
        "Event",
        compute="_compute_event",
        store=True,
    )

    def _event_depends(self):
        depends = ["analytic_line_ids", "contract_id"]
        if "source_id" in self.env["account.move"]._fields:
            depends += ["move_id.source_id", "move_id.campaign_id"]
        return depends

    @api.depends(lambda self: self._event_depends())
    def _compute_event(self):
        """The line of a contract has no event, even when its invoice or its
        analytic accounts lead to one: the event is where the contract comes
        from (its origin), and the line would be thanked as a donation to it.
        The event of another line, once set, is kept. Otherwise it is found
        from:
        - the UTM of the invoice: the event whose source it is, or the
          peer-to-peer event whose campaign it is;
        - the analytic accounts of the line (history: the accounts of events
          migrated from v14 are in other plans, each in its own column)."""
        event_obj = self.env["crm.event.compassion"]
        analytic_obj = self.env["account.analytic.account"]
        move_utm = "source_id" in self.env["account.move"]._fields
        for line in self:
            if line.contract_id:
                line.event_id = False
                continue
            if line.event_id:
                line.event_id = line.event_id
                continue
            event = event_obj
            if move_utm and line.move_id.source_id:
                event = event_obj.search(
                    [("source_id", "=", line.move_id.source_id.id)], limit=1
                )
            if not event and move_utm and line.move_id.campaign_id:
                # Only a peer-to-peer event is its campaign: the other events
                # of a campaign (e.g. a tour) are found by their source
                events = event_obj.search(
                    [
                        ("campaign_id", "=", line.move_id.campaign_id.id),
                        ("type", "in", PEER_TO_PEER_TYPES),
                    ],
                    limit=2,
                )
                event = events if len(events) == 1 else event
            if not event:
                event = analytic_obj.union(
                    *(al._get_analytic_accounts() for al in line.analytic_line_ids)
                ).mapped("event_id")[:1]
            line.event_id = event

    @api.onchange("contract_id")
    def on_change_contract_id(self):
        """Push Ambassador to invoice line."""
        if self.contract_id.ambassador_id:
            self.user_id = self.contract_id.ambassador_id

    def unlink(self):
        events = self.analytic_line_ids._get_events()
        res = super().unlink()
        events._recompute_expenses()
        return res

    def generate_thank_you(self):
        """
        - Include a receipt for Ambassadors when generating thank you letters
        - Do not group communications which have not the same event linked:
        the lines without event have their own communication.
        - The line of a contract is thanked without event, even when it still
        holds one from its history: it loses it, as the texts read it.
        - Propagate event to the communication and use the creator of the event
        as the default thanker.
        """
        self.filtered(lambda line: line.contract_id and line.event_id).event_id = False
        events = self.mapped("event_id")
        lines_without_event = self.filtered(lambda line: not line.event_id)
        result = []
        if lines_without_event:
            result = super(
                MoveLine,
                lines_without_event.with_context(
                    same_job_search=[("event_id", "=", False)]
                ),
            ).generate_thank_you()
        if not events:
            return result

        event_mapping = {
            event: self.filtered(lambda ivl, ev=event: ivl.event_id == ev)
            for event in events
        }
        generated_comm_ids = list(result) if isinstance(result, list) else []
        for event, move_lines in event_mapping.items():
            default_communication_config = event.communication_config_id
            # Special case for gifts : never put in event donation
            if "gift" in move_lines.mapped("move_id.invoice_category"):
                default_communication_config = False
            generated_comm_ids += super(
                MoveLine,
                move_lines.with_context(
                    same_job_search=[("event_id", "=", event.id)],
                    default_event_id=event.id,
                    default_user_id=event.user_id.id,
                    default_communication_config=default_communication_config,
                ),
            ).generate_thank_you()

            if event.ambassador_config_id:
                ambassador_mapping = {
                    ambassador: move_lines.filtered(
                        lambda ivl, amb=ambassador: ivl.user_id == amb
                    )
                    for ambassador in move_lines.mapped("user_id").filtered(
                        "receive_ambassador_receipts"
                    )
                }
                ambassador_receipts = self.env["partner.communication.job"]
                for ambassador, donations in ambassador_mapping.items():
                    if "gift" not in donations.mapped("move_id.invoice_category"):
                        ambassador_receipts += ambassador_receipts.create(
                            {
                                "partner_id": ambassador.id,
                                "object_ids": donations.ids,
                                "config_id": event.ambassador_config_id.id,
                            }
                        )
        return generated_comm_ids
