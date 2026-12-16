def migrate(cr, version):
    """Give the module's id to a Polish language entered by hand, so that the
    data file completes it instead of creating a second one."""
    cr.execute(
        """
        SELECT l.id
          FROM res_lang_compassion l
         WHERE (lower(trim(l.name->>'en_US')) = 'polish' OR l.code_iso = 'pol')
           AND NOT EXISTS (
                SELECT 1 FROM ir_model_data d
                 WHERE d.model = 'res.lang.compassion' AND d.res_id = l.id)
         ORDER BY l.id
         LIMIT 1
        """
    )
    row = cr.fetchone()
    if not row:
        return
    cr.execute(
        """
        INSERT INTO ir_model_data (module, name, model, res_id, noupdate)
        VALUES ('advanced_translation', 'lang_compassion_polish',
                'res.lang.compassion', %s, false)
        ON CONFLICT (module, name) DO NOTHING
        """,
        row,
    )
