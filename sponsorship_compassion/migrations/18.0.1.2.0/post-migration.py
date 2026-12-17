from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Count the church members again, only the contacts (not the other
    addresses or the e-mail aliases of someone). Only the
    partners that have or had members: about 1,400 records and 13,000
    members, done in a few seconds, so no queue job is needed."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute(
        """
        SELECT church_id FROM res_partner WHERE church_id IS NOT NULL
        UNION
        SELECT id FROM res_partner WHERE church_member_count > 0
        """
    )
    churches = (
        env["res.partner"]
        .with_context(active_test=False)
        .browse([row[0] for row in cr.fetchall()])
    )
    env.add_to_compute(churches._fields["church_member_count"], churches)
    churches.flush_recordset(["church_member_count"])
