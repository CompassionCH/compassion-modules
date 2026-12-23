from openupgradelib import openupgrade


def migrate(cr, version):
    """Clear the event of the contract lines still to be paid, which are thanked
    once paid. The paid ones keep it as history, and so do the journal entries:
    they are never paid, but thanked when posted."""
    if not version:
        return
    openupgrade.logged_query(
        cr,
        """
        UPDATE account_move_line l
        SET event_id = NULL
        FROM account_move m
        WHERE m.id = l.move_id
            AND m.move_type != 'entry'
            AND l.contract_id IS NOT NULL
            AND l.event_id IS NOT NULL
            AND l.payment_state IN ('not_paid', 'in_payment', 'partial', 'blocked')
        """,
    )
