##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#    @author: Emanuel Cino <ecino@compassion.ch>
#
#    The licence is in the file __manifest__.py
#
##############################################################################
import logging
from collections import defaultdict, namedtuple

import psycopg2
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL

_logger = logging.getLogger(__name__)

# Where the dossiers of children and projects find their terms.
# - kind "record": a translated field of a term record shared by many children
#   or projects (hobby, church facility, month...)
# - kind "selection": the label of a fixed selection value (gender,
#   education level...), stored in ir.model.fields.selection
TermSource = namedtuple(
    "TermSource", ["scope", "owner_model", "path", "term_model", "term_field", "kind"]
)

# Terms registered only when a consigned or sponsored child, or its project,
# uses them: most of the languages known by Compassion are never in a dossier.
USED_ONLY_TERM_MODELS = ("res.lang.compassion",)

SUMMARY_MAX_TERMS = 50


class GmcTerm(models.Model):
    """Review register of the terms received from GMC.

    One row per term. The translations stay in the translated field of the
    term record (or of the selection label): this register only holds the
    review status, so that the dossiers read the translations as before.
    """

    _name = "compassion.gmc.term"
    _description = "GMC term translation"
    _order = "usage_count desc, category, name, id"

    name = fields.Char("English term", required=True, readonly=True, index="trigram")
    res_model = fields.Char("Term model", required=True, readonly=True, index=True)
    res_id = fields.Many2oneReference(
        "Term ID", model_field="res_model", required=True, readonly=True, index=True
    )
    res_field = fields.Char("Translated field", required=True, readonly=True)
    category = fields.Char(
        required=True,
        readonly=True,
        index=True,
        help="Term model, or model and field for selection labels.",
    )
    used_for_child = fields.Boolean("Used for children", readonly=True)
    used_for_project = fields.Boolean("Used for projects", readonly=True)
    state = fields.Selection(
        [("to_review", "To review"), ("reviewed", "Reviewed")],
        default="to_review",
        required=True,
        index=True,
    )
    missing_translation = fields.Boolean(
        readonly=True,
        help="At least one language has no translation, or the same text "
        "as the English term.",
    )
    gmc_fetch_done = fields.Boolean(
        "Fetched from GMC",
        readonly=True,
        help="The translations were already requested from GMC. The term is "
        "no longer fetched automatically when a child or project uses it.",
    )
    usage_count = fields.Integer(
        "Usage",
        default=0,
        readonly=True,
        help="Number of consigned or sponsored children and of their projects "
        "using the term. Refreshed every day.",
    )
    summary_sent = fields.Boolean(
        "Sent in summary",
        readonly=True,
        help="The term was sent in the daily summary to the reviewers.",
    )
    reviewed_by_id = fields.Many2one("res.users", readonly=True)
    reviewed_date = fields.Datetime(readonly=True)

    _sql_constraints = [
        (
            "term_uniq",
            "unique(res_model, res_id, res_field)",
            "A GMC term can only be registered once.",
        )
    ]

    def write(self, vals):
        # The rows point at shared terms that are translated with sudo: only
        # the system changes them, and users go through the review methods.
        if not self.env.su:
            raise AccessError(
                _("GMC terms can only be changed from the review screen.")
            )
        return super().write(vals)

    ##########################################################################
    #                             TERM SOURCES                               #
    ##########################################################################
    @api.model
    def _get_term_sources(self):
        """Read the terms used by the dossiers from the translated_fields of
        children and projects.
        Translated texts of the child or project itself, and selections built
        by a method (their labels are code translations), are left out.
        :return: list of TermSource
        """
        sources = []
        for scope, owner_model in (
            ("child", "compassion.child"),
            ("project", "compassion.project"),
        ):
            owner = self.env[owner_model]
            for path in owner.translated_fields:
                relation, _sep, fname = path.rpartition(".")
                model = owner
                for part in relation.split(".") if relation else []:
                    model = self.env[model._fields[part].comodel_name]
                field = model._fields[fname]
                if relation and field.translate is True:
                    kind = "record"
                elif field.type == "selection" and isinstance(field.selection, list):
                    kind = "selection"
                else:
                    continue
                sources.append(
                    TermSource(scope, owner_model, path, model._name, fname, kind)
                )
        return sources

    @api.model
    def _get_category(self, source):
        if source.kind == "record":
            return source.term_model
        return f"{source.term_model},{source.term_field}"

    @api.model
    def _get_selection_records(self, model_name, fname):
        return self.env["ir.model.fields"].sudo()._get(model_name, fname).selection_ids

    @api.model
    def _get_targets(self, owners=None):
        """Find the terms to register.
        :param owners: children or projects whose terms are wanted. All terms
                       of all sources when not given.
        :return: {(res_model, res_id, res_field): {category, used_for_*}}
        """
        targets = {}
        usage_domains = self._get_usage_domains() if owners is None else {}
        for source in self._get_term_sources():
            if owners is not None and owners._name != source.owner_model:
                continue
            if source.kind == "record":
                relation = source.path.rpartition(".")[0]
                if owners is not None:
                    terms = owners.mapped(relation)
                elif source.term_model in USED_ONLY_TERM_MODELS:
                    terms = (
                        self.env[source.owner_model]
                        .sudo()
                        .search(usage_domains[source.owner_model])
                        .mapped(relation)
                    )
                else:
                    terms = self.env[source.term_model].sudo().search([])
                keys = [(terms._name, tid, source.term_field) for tid in terms.ids]
            else:
                selections = self._get_selection_records(
                    source.term_model, source.term_field
                )
                if owners is not None:
                    values = set(owners.mapped(source.path))
                    selections = selections.filtered(lambda s, v=values: s.value in v)
                keys = [(selections._name, sid, "name") for sid in selections.ids]
            for key in keys:
                vals = targets.setdefault(
                    key,
                    {
                        "category": self._get_category(source),
                        "used_for_child": False,
                        "used_for_project": False,
                    },
                )
                vals[f"used_for_{source.scope}"] = True
        return targets

    @api.model
    def _find_rows(self, keys):
        """:return: register rows of the given (res_model, res_id, res_field)"""
        by_model = defaultdict(list)
        for res_model, res_id, _res_field in keys:
            by_model[res_model].append(res_id)
        rows = self.browse()
        for res_model, res_ids in by_model.items():
            rows |= self.search(
                [("res_model", "=", res_model), ("res_id", "in", res_ids)]
            )
        keys = set(keys)
        return rows.filtered(lambda r: (r.res_model, r.res_id, r.res_field) in keys)

    ##########################################################################
    #                             SYNCHRONIZATION                            #
    ##########################################################################
    @api.model
    def _sync_terms(self, owners):
        """Register the terms used by the given children or projects.
        New terms are put in review.
        :return: register rows of all terms used by the owners
        """
        targets = self._get_targets(owners)
        rows = self._find_rows(list(targets))
        rows._refresh_translation_status()
        known = {(r.res_model, r.res_id, r.res_field) for r in rows}
        new_targets = {k: v for k, v in targets.items() if k not in known}
        rows |= self._create_rows(new_targets)
        return rows

    @api.model
    def _sync_all_terms(self, initial=False):
        """Register all terms, remove the rows of deleted terms and refresh
        the English term, the missing translations and the usage counts.
        :param initial: rows created for terms already translated in all
                        languages are marked as reviewed
        """
        targets = self._get_targets()
        rows = self.search([])
        not_targeted = rows.filtered(
            lambda r: (r.res_model, r.res_id, r.res_field) not in targets
        )
        # A reviewed term no longer used keeps its review
        kept = not_targeted.filtered(
            lambda r: r.res_model in USED_ONLY_TERM_MODELS
            and r.state == "reviewed"
            and r._get_target()
        )
        (not_targeted - kept).unlink()
        rows -= not_targeted - kept
        for row in rows - kept:
            vals = targets[(row.res_model, row.res_id, row.res_field)]
            if any(row[key] != value for key, value in vals.items()):
                row.write(vals)
        known = {(r.res_model, r.res_id, r.res_field) for r in rows}
        new_rows = self._create_rows(
            {k: v for k, v in targets.items() if k not in known}
        )
        rows._refresh_translation_status()
        if initial:
            new_rows.filtered(lambda r: not r.missing_translation).write(
                {"state": "reviewed"}
            )
        self._refresh_usage_counts()
        return True

    @api.model
    def _create_rows(self, targets):
        """Create the register rows of new terms.
        Several GMC messages can bring the same new term at the same time:
        a term registered meanwhile by another transaction is skipped.
        """
        vals_list = [
            dict(vals, res_model=res_model, res_id=res_id, res_field=res_field)
            for (res_model, res_id, res_field), vals in targets.items()
        ]
        if not vals_list:
            return self.browse()
        translations = self._read_translations(list(targets))
        languages = [code for code, _name in self._get_review_languages()]
        for vals in vals_list:
            values = translations.get(
                (vals["res_model"], vals["res_id"], vals["res_field"]), {}
            )
            vals["name"] = values.get("en_US") or "?"
            vals["missing_translation"] = bool(
                self._get_missing_languages(values, languages)
            )
        rows = self.browse()
        for vals in vals_list:
            try:
                with self.env.cr.savepoint():
                    rows |= self.create(vals)
            except psycopg2.errors.UniqueViolation:
                _logger.info(
                    "GMC term %s,%s already registered by another transaction",
                    vals["res_model"],
                    vals["res_id"],
                )
        return rows

    def _refresh_translation_status(self):
        """Update the English term and the missing translation flag from the
        translated field of the terms."""
        translations = self._read_translations(
            [(r.res_model, r.res_id, r.res_field) for r in self]
        )
        languages = [code for code, _name in self._get_review_languages()]
        for row in self:
            values = translations.get((row.res_model, row.res_id, row.res_field), {})
            vals = {
                "name": values.get("en_US") or row.name,
                "missing_translation": bool(
                    self._get_missing_languages(values, languages)
                ),
            }
            if any(row[key] != value for key, value in vals.items()):
                row.write(vals)

    @api.model
    def _get_usage_domains(self):
        """:return: {owner model: domain of the children or projects whose
        dossiers are read}, i.e. consigned or sponsored children and their
        projects"""
        child_domain = [("state", "in", ["N", "P"])]
        groups = (
            self.env["compassion.child"]
            .sudo()
            ._read_group(child_domain, groupby=["project_id"])
        )
        project_ids = [project.id for (project,) in groups if project]
        return {
            "compassion.child": child_domain,
            "compassion.project": [("id", "in", project_ids)],
        }

    @api.model
    def _refresh_usage_counts(self):
        """Count the consigned or sponsored children, and their projects, that
        use each term."""
        domains = self._get_usage_domains()
        counts = defaultdict(int)
        for source in self._get_term_sources():
            relation, _sep, fname = source.path.rpartition(".")
            if "." in relation or (relation and source.kind == "selection"):
                # Only terms linked directly to the child or project are
                # counted: no source reaches its terms further today
                continue
            groupby = relation or fname
            owner = self.env[source.owner_model].sudo()
            groups = owner._read_group(
                domains[source.owner_model], groupby=[groupby], aggregates=["__count"]
            )
            if source.kind == "record":
                for term, count in groups:
                    if term:
                        counts[(term._name, term.id, source.term_field)] += count
            else:
                selection_ids = {
                    s.value: s.id
                    for s in self._get_selection_records(
                        source.term_model, source.term_field
                    )
                }
                for value, count in groups:
                    if value in selection_ids:
                        key = (
                            "ir.model.fields.selection",
                            selection_ids[value],
                            "name",
                        )
                        counts[key] += count
        for row in self.search([]):
            count = counts.get((row.res_model, row.res_id, row.res_field), 0)
            if row.usage_count != count:
                row.usage_count = count

    ##########################################################################
    #                             TRANSLATIONS                               #
    ##########################################################################
    @api.model
    def _get_review_languages(self):
        """Languages in which GMC terms are translated.
        :return: list of (lang code, language name)
        """
        compassion_langs = self.env["res.lang.compassion"].search(
            [
                ("translatable", "=", True),
                ("code_iso", "!=", "eng"),
                ("lang_id.active", "=", True),
            ]
        )
        languages = {}
        for lang in compassion_langs.mapped("lang_id"):
            if lang.code != "en_US":
                languages[lang.code] = lang.name
        return sorted(languages.items(), key=lambda item: item[1])

    @api.model
    def _get_missing_languages(self, values, languages):
        """A translation is missing when empty or the same as the English."""
        english = (values.get("en_US") or "").strip()
        return [
            code
            for code in languages
            if not (values.get(code) or "").strip()
            or (values.get(code) or "").strip() == english
        ]

    @api.model
    def _read_translations(self, keys):
        """Read all translations of the terms, as stored in the database.
        Terms without English text use their GMC name as English.
        :param keys: list of (res_model, res_id, res_field)
        :return: {(res_model, res_id, res_field): {lang: value}}
        """
        by_field = defaultdict(list)
        for res_model, res_id, res_field in keys:
            by_field[(res_model, res_field)].append(res_id)
        res = {}
        for (res_model, res_field), res_ids in by_field.items():
            model = self.env[res_model]
            name_field = self._get_gmc_name_field(model, res_field)
            model.flush_model([res_field] + ([name_field] if name_field else []))
            self.env.cr.execute(
                SQL(
                    "SELECT id, %s, %s FROM %s WHERE id = ANY(%s)",
                    SQL.identifier(res_field),
                    SQL.identifier(name_field) if name_field else SQL("NULL"),
                    SQL.identifier(model._table),
                    res_ids,
                )
            )
            for res_id, values, gmc_name in self.env.cr.fetchall():
                values = dict(values or {})
                if not values.get("en_US") and gmc_name:
                    values["en_US"] = gmc_name
                res[(res_model, res_id, res_field)] = values
        return res

    @api.model
    def _get_gmc_name_field(self, model, res_field):
        """GMC picklists keep the name given by GMC apart from their
        translated value. Other texts are known at GMC by their English text.
        :return: the untranslated field holding the name given by GMC
        """
        if res_field != "name" and isinstance(
            model, self.env.registry["connect.multipicklist"]
        ):
            return "name"
        return None

    @api.model
    def _write_translation(self, target, res_field, lang, value):
        """Write the translation of a term in one language.
        The GMC name is stored as English text when the term has none, so
        that the translation doesn't become the English text.
        :param value: the translation, or False to fall back to English
        """
        if target._name == "ir.model.fields.selection":
            self._write_selection_translation(target, lang, value)
            return
        translations = {lang: value or False}
        if not target.with_context(lang="en_US")[res_field]:
            name_field = self._get_gmc_name_field(target, res_field)
            if name_field and target[name_field]:
                translations["en_US"] = target[name_field]
        target.update_field_translations(res_field, translations)

    @api.model
    def _write_selection_translation(self, selection, lang, value):
        """Store the translation of a selection label with SQL: writing a
        selection with the ORM reloads the models of every worker. Only the
        caches holding the labels are cleared, in every worker.
        """
        selection.flush_recordset(["name"])
        if value:
            update = SQL("name || jsonb_build_object(%s, %s::text)", lang, value)
        else:
            update = SQL("name - %s", lang)
        self.env.cr.execute(
            SQL(
                "UPDATE ir_model_fields_selection SET name = %s WHERE id = %s",
                update,
                selection.id,
            )
        )
        selection.invalidate_recordset(["name"])
        self.env.registry.clear_cache()

    def _get_target(self):
        self.ensure_one()
        return self.env[self.res_model].sudo().browse(self.res_id).exists()

    def set_translation(self, lang, value):
        """Save the translation of the term entered in the review screen.
        :param lang: language code
        :param value: the translation. Empty to fall back to the English term.
        :return: the row data of the review screen
        """
        self.ensure_one()
        # The translated records are shared reference data written with sudo:
        # the write access on the register decides who can translate.
        self.check_access("write")
        if lang not in dict(self._get_review_languages()):
            raise UserError(_("Terms are not translated in %(lang)s.", lang=lang))
        target = self._get_target()
        if not target:
            raise UserError(_("This term was removed."))
        self._write_translation(target, self.res_field, lang, (value or "").strip())
        self.sudo()._refresh_translation_status()
        return self._get_review_rows()[0]

    def action_validate(self):
        self.check_access("write")
        self.sudo().write(
            {
                "state": "reviewed",
                "reviewed_by_id": self.env.uid,
                "reviewed_date": fields.Datetime.now(),
            }
        )
        return True

    def action_reset_to_review(self):
        self.check_access("write")
        self.sudo().write(
            {"state": "to_review", "reviewed_by_id": False, "reviewed_date": False}
        )
        return True

    ##########################################################################
    #                             REVIEW SCREEN                              #
    ##########################################################################
    @api.model
    def _get_category_labels(self, categories):
        labels = {}
        for category in categories:
            model_name, _sep, fname = category.partition(",")
            label = self.env["ir.model"]._get(model_name).name or model_name
            if fname:
                field_desc = self.env[model_name].fields_get([fname], ["string"])
                label = f"{label} / {field_desc[fname]['string']}"
            labels[category] = label
        return labels

    def _get_review_rows(self):
        languages = [code for code, _name in self._get_review_languages()]
        translations = self._read_translations(
            [(r.res_model, r.res_id, r.res_field) for r in self]
        )
        labels = self._get_category_labels(set(self.mapped("category")))
        rows = []
        for row in self:
            values = translations.get((row.res_model, row.res_id, row.res_field), {})
            rows.append(
                {
                    "id": row.id,
                    "category": row.category,
                    "category_label": labels[row.category],
                    "english": values.get("en_US") or row.name,
                    "translations": {
                        code: values.get(code) or "" for code in languages
                    },
                    "missing": self._get_missing_languages(values, languages),
                    "state": row.state,
                    "usage_count": row.usage_count,
                    "res_model": row.res_model,
                    "res_id": row.res_id,
                    "can_open": row.res_model != "ir.model.fields.selection",
                }
            )
        return rows

    @api.model
    def _get_owner_review_count(self, owner):
        """:return: number of terms used by the child or project to review"""
        rows = self.sudo()._find_rows(list(self._get_targets(owner)))
        return len(rows.filtered(lambda r: r.state == "to_review"))

    @api.model
    def _get_fetch_notification(self, translated):
        """:return: client action telling how many terms GMC translated"""
        if translated:
            message = _(
                "GMC translated %(count)s terms. Review them in the terms "
                "of the record.",
                count=len(translated),
            )
        else:
            message = _("GMC gave no new translation.")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": message,
                "type": "success" if translated else "info",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    @api.model
    def _get_owner_rows(self, owner_model, owner_id):
        if owner_model not in ("compassion.child", "compassion.project"):
            raise UserError(_("Terms can only be reviewed for children or projects."))
        owner = self.env[owner_model].browse(owner_id)
        owner.check_access("read")
        return self.sudo()._sync_terms(owner).sudo(False)

    @api.model
    def get_review_data(self, params):
        """Data of the review screen.
        :param params: dict with the filters state, scope, category, search,
                       missing_only, owner_model, owner_id, and offset, limit
        :return: dict with languages, categories, rows and total
        """
        self.check_access("read")
        owner_domain = []
        if params.get("owner_model") and params.get("owner_id"):
            owner_rows = self._get_owner_rows(params["owner_model"], params["owner_id"])
            owner_domain = [("id", "in", owner_rows.ids)]
        domain = list(owner_domain)
        if params.get("state") in ("to_review", "reviewed"):
            domain.append(("state", "=", params["state"]))
        if params.get("scope") in ("child", "project"):
            domain.append((f"used_for_{params['scope']}", "=", True))
        if params.get("category"):
            domain.append(("category", "=", params["category"]))
        if params.get("search"):
            domain.append(("name", "ilike", params["search"]))
        if params.get("missing_only"):
            domain.append(("missing_translation", "=", True))
        offset = params.get("offset") or 0
        limit = params.get("limit") or 80
        rows = self.search(domain, offset=offset, limit=limit)
        categories = {category for (category,) in self._read_group([], ["category"])}
        labels = self._get_category_labels(categories)
        return {
            "languages": [
                {"code": code, "name": name}
                for code, name in self._get_review_languages()
            ],
            "categories": sorted(
                ({"key": key, "label": label} for key, label in labels.items()),
                key=lambda c: c["label"],
            ),
            "rows": rows._get_review_rows(),
            "total": self.search_count(domain),
            "to_review_count": self.search_count(
                owner_domain + [("state", "=", "to_review")]
            ),
        }

    ##########################################################################
    #                             DAILY SUMMARY                              #
    ##########################################################################
    @api.model
    def _cron_sync_and_notify(self):
        self.sudo()._sync_all_terms()
        self.sudo()._notify_new_terms()

    @api.model
    def _get_summary_users(self):
        param = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("message_center_compassion.translate_notify_ids", "")
        )
        user_ids = [int(uid) for uid in param.split(",") if uid.strip().isdigit()]
        return self.env["res.users"].sudo().browse(user_ids).exists()

    @api.model
    def _mark_all_terms_as_sent(self):
        """The next summary only sends the terms registered from now."""
        self.search([("summary_sent", "=", False)]).write({"summary_sent": True})

    @api.model
    def _notify_new_terms(self):
        """Send to the reviewers the terms to review not sent yet. Without
        reviewer, the terms wait for the next summary."""
        new_terms = self.search(
            [("state", "=", "to_review"), ("summary_sent", "=", False)]
        )
        if not new_terms:
            return False
        users = self._get_summary_users()
        if not users:
            _logger.error(
                "%s new GMC terms to review, but nobody receives the summary: "
                "fill in 'Translate missing GMC values' in the Sponsorship "
                "settings.",
                len(new_terms),
            )
            return False
        new_terms.write({"summary_sent": True})
        for lang, lang_users in users.grouped(lambda u: u.lang or "en_US").items():
            terms = new_terms.with_context(lang=lang)
            self.env["mail.thread"].with_context(lang=lang).message_notify(
                partner_ids=lang_users.partner_id.ids,
                subject=terms.env._("New GMC terms to review"),
                body=terms._get_summary_body(),
                subtype_xmlid="mail.mt_note",
                email_layout_xmlid="mail.mail_notification_light",
            )
        return True

    def _get_summary_body(self):
        labels = self._get_category_labels(set(self.mapped("category")))
        terms_by_category = defaultdict(list)
        for term in self[:SUMMARY_MAX_TERMS]:
            terms_by_category[labels[term.category]].append(term.name)
        items = Markup("").join(
            Markup("<li><b>%s</b>: %s</li>") % (category, ", ".join(names))
            for category, names in sorted(terms_by_category.items())
        )
        base_url = self[:1].get_base_url()
        url = f"{base_url}/odoo/action-child_compassion.action_gmc_term_review"
        body = Markup("<p>%s</p><ul>%s</ul>") % (
            _(
                "%(count)s new terms received from GMC are waiting for review.",
                count=len(self),
            ),
            items,
        )
        if len(self) > SUMMARY_MAX_TERMS:
            body += Markup("<p>%s</p>") % _(
                "And %(count)s more.", count=len(self) - SUMMARY_MAX_TERMS
            )
        body += Markup('<p><a href="%s">%s</a></p>') % (
            url,
            escape(_("Review the terms")),
        )
        return body
