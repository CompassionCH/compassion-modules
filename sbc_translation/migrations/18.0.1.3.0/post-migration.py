from openupgradelib import openupgrade


@openupgrade.migrate()
def migrate(env, version):
    # Translators can already see these badges on the platform: do not announce them
    # as new ones.
    openupgrade.logged_query(
        env.cr,
        """
        UPDATE translation_user_badge
        SET notified_date = COALESCE(unlocked_date, create_date)
        WHERE notified_date IS NULL
        """,
    )
