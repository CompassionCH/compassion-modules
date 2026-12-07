# The currency of a gift threshold becomes required (one rule per gift type
# and currency): a rule without currency held USD amounts, the currency of
# the official limits.


def migrate(cr, version):
    cr.execute(
        """
        UPDATE gift_threshold_settings
        SET currency_id = (
            SELECT res_id FROM ir_model_data
            WHERE module = 'base' AND name = 'USD'
        )
        WHERE currency_id IS NULL
        """
    )
