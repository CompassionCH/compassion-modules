def migrate(cr, version):
    """Fill the child stored on the letters (T3810).

    The field was not stored between November 2025 and October 2026, and Odoo
    does not fill a stored field again when its column already exists: letters
    created in between, as on Nordic, had no child.
    """
    if not version:
        return
    cr.execute(
        """
        UPDATE correspondence c
           SET child_id = r.child_id
          FROM recurring_contract r
         WHERE r.id = c.sponsorship_id
           AND c.child_id IS DISTINCT FROM r.child_id
        """
    )
