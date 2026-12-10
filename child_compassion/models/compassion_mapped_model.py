import logging
import re
from contextlib import contextmanager

from odoo import _, models
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

from odoo.addons.message_center_compassion.tools.onramp_connector import OnrampConnector

_logger = logging.getLogger(__name__)


class MappedModel(models.AbstractModel):
    _inherit = "compassion.mapped.model"

    @property
    def translated_fields(self):
        """
        Should return all fields that contain terms translated.
        """
        return []

    def _get_term_gmc_action(self):
        """:return: the GMC action giving the data whose terms are translated"""
        return self.env["gmc.action"]

    def _get_term_job_channel(self):
        return "root"

    def _update_term_description(self):
        """Generate again the description of the record, after its terms
        received new translations."""

    @contextmanager
    def _isolated_term_task(self, task):
        """Run a task of the GMC terms for the records in a savepoint: a
        failure is logged, and the other records and the calling flow go on.
        :param task: what the task does, for the log
        """
        try:
            with self.env.cr.savepoint():
                yield
        except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
            raise
        except Exception:
            _logger.exception("Could not %s for %s %s", task, self._name, self.ids)

    def _fetch_translations(self, gmc_action):
        """
        Ask GMC the data of the records in each translatable language, and
        translate the terms that have no translation yet. Translations entered
        by users are kept.
        The terms and selection labels are shared by all records: their
        translations are written with sudo.

        A record whose data can't be fetched is logged and the other records
        go on. GMC changes to reviewed terms are put back in review.

        :param gmc_action: GMC action giving the record data
        :return: register rows (compassion.gmc.term) of the terms that
                 received a translation
        """
        onramp = OnrampConnector(self.env)
        term_obj = self.env["compassion.gmc.term"].sudo()
        languages = (
            self.env["res.lang.compassion"]
            .with_context(lang="en_US")
            .search(
                [
                    ("translatable", "=", True),
                    ("code_iso", "!=", "eng"),
                    ("lang_id.active", "=", True),
                ]
            )
        )
        translated_keys = set()
        for record in self:
            with record._isolated_term_task("fetch the GMC translations"):
                translated_keys |= record._fetch_record_translations(
                    onramp, gmc_action, languages
                )
        translated = term_obj._find_rows(list(translated_keys))
        translated._refresh_translation_status()
        translated.filtered(lambda r: r.state == "reviewed").write(
            {"state": "to_review", "reviewed_by_id": False, "reviewed_date": False}
        )
        return translated

    def _fetch_record_translations(self, onramp, gmc_action, languages):
        """Ask GMC the data of one record in the languages, and translate its
        terms.
        :return: set of (res_model, res_id, res_field) of the translated terms
        """
        self.ensure_one()
        service_url = self._get_service_url(gmc_action)
        english_data = None
        # The terms are fetched again later until every language answered
        all_answered = bool(languages)
        translated_keys = set()
        for lang in languages:
            gmc_result = onramp.send_message(
                service_url + f"?FinalLanguage={lang.name}", "GET"
            )
            if gmc_result.get("code") != 200:
                _logger.warning("Language not available at GMC: %s", lang.name)
                all_answered = False
                continue
            if english_data is None:
                english_result = onramp.send_message(service_url, "GET")
                if english_result.get("code") != 200:
                    _logger.warning(
                        "English data not available at GMC for %s",
                        self.display_name,
                    )
                    all_answered = False
                    break
                english_data = self._unwrap_gmc_data(english_result, gmc_action)
            translated_keys |= self._apply_gmc_translations(
                lang.lang_id.code,
                gmc_action,
                self._unwrap_gmc_data(gmc_result, gmc_action),
                english_data,
            )
        if all_answered:
            self.env["compassion.gmc.term"].sudo()._sync_terms(self).write(
                {"gmc_fetch_done": True}
            )
        return translated_keys

    @staticmethod
    def _unwrap_gmc_data(gmc_result, gmc_action):
        """:return: list of the records data received from GMC"""
        gmc_data = gmc_result.get("content") or {}
        if gmc_action.connect_answer_wrapper and isinstance(gmc_data, dict):
            gmc_data = gmc_data.get(gmc_action.connect_answer_wrapper) or []
        # We want to deal with all possible received values, there can be
        # multiple.
        if not isinstance(gmc_data, list):
            gmc_data = [gmc_data]
        return gmc_data

    def _apply_gmc_translations(self, lang_code, gmc_action, gmc_data, english_data):
        """
        Write the translations found in GMC data for the terms of the record
        that are not translated in the given language.

        :return: set of (res_model, res_id, res_field) of the translated terms
        """
        self.ensure_one()
        term_obj = self.env["compassion.gmc.term"].sudo()
        translated = set()
        for path in self.translated_fields:
            relation, _sep, fname = path.rpartition(".")
            targets = (self.mapped(relation) if relation else self).sudo()
            field = targets._fields[fname]
            if field.type == "selection":
                if not isinstance(field.selection, list):
                    # Labels given by a method are translated in the code
                    continue
                selections = term_obj._get_selection_records(targets._name, fname)
                for key in set(targets.mapped(fname)) - {False}:
                    selection = selections.filtered(lambda s, k=key: s.value == k)
                    english = selection.with_context(lang="en_US").name
                    if not selection or (
                        selection.with_context(lang=lang_code).name != english
                    ):
                        continue
                    # GMC sends the label (Female) or the value (Primary)
                    translation = self._find_translation(
                        path, english, gmc_action, gmc_data, english_data
                    ) or self._find_translation(
                        path, key, gmc_action, gmc_data, english_data
                    )
                    if isinstance(translation, str) and translation not in (
                        english,
                        key,
                    ):
                        term_obj._write_translation(
                            selection, "name", lang_code, translation
                        )
                        translated.add((selection._name, selection.id, "name"))
            elif field.translate is True:
                for target in targets:
                    english = target.with_context(lang="en_US")[fname]
                    if english and target.with_context(lang=lang_code)[fname] != (
                        english
                    ):
                        continue
                    name_field = term_obj._get_gmc_name_field(target, fname)
                    gmc_term = target[name_field] if name_field else english
                    if not gmc_term:
                        continue
                    translation = self._find_translation(
                        path, gmc_term, gmc_action, gmc_data, english_data
                    )
                    if isinstance(translation, str) and translation not in (
                        english,
                        gmc_term,
                    ):
                        term_obj._write_translation(
                            target, fname, lang_code, translation
                        )
                        translated.add((target._name, target.id, fname))
        return translated

    def _fetch_gmc_term_translations(self):
        """Fetch the translations of the terms of the records from GMC, and
        generate again the descriptions that show them.
        :return: register rows of the terms that received a translation
        """
        gmc_action = self._get_term_gmc_action()
        if not gmc_action:
            return self.env["compassion.gmc.term"]
        translated = self._fetch_translations(gmc_action)
        if translated:
            for record in self:
                with record._isolated_term_task("generate the description"):
                    record._update_term_description()
        return translated

    def _schedule_gmc_term_fetch(self):
        """Register the terms of the records after an update from GMC, and
        fetch in a background job the translations of the new terms.
        This side task never stops the update of the records.
        """
        with self._isolated_term_task("register the GMC terms"):
            term_obj = self.env["compassion.gmc.term"].sudo()
            terms = term_obj._sync_terms(self)
            to_fetch = {
                (t.res_model, t.res_id, t.res_field)
                for t in terms
                if t.missing_translation and not t.gmc_fetch_done
            }
            # Only the records using such terms are asked to GMC
            records = self.filtered(lambda r: to_fetch & set(term_obj._get_targets(r)))
            if records:
                records.with_delay_sh(
                    "_fetch_gmc_term_translations",
                    channel=self._get_term_job_channel(),
                )

    def action_open_gmc_terms(self):
        """Open the review screen of the terms used by the record."""
        self.ensure_one()
        return {
            "type": "ir.actions.client",
            "tag": "child_compassion.gmc_term_review",
            "name": _("Terms of %(name)s", name=self.display_name),
            "context": {
                "gmc_term_owner_model": self._name,
                "gmc_term_owner_id": self.id,
            },
        }

    def _get_service_url(self, gmc_action):
        assert gmc_action.model == self._name
        self.ensure_one()
        url_endpoint = gmc_action.connect_service

        def _replace_object_string(object_match):
            """Takes a string like ${object.field} and returns the field."""
            field_name = object_match.groups()[1]
            field_value = self.mapped(field_name)[0]
            return str(field_value)

        if "${object" in url_endpoint:
            url_endpoint = re.sub(
                r"\$\{(object\.)(.+?)\}",
                lambda match: _replace_object_string(match),
                url_endpoint,
            )
        return url_endpoint

    def _find_translation(
        self, field_name, gmc_term, gmc_action, gmc_data, gmc_english_data
    ):
        """
        Find a translation inside received GMC data. It will traverse
        the data in order to extract the desired values.

        :param field_name: full field_name (in Odoo) used to lookup inside
                           gmc_data
        :param gmc_term: english value of the term expected from GMC
        :param gmc_action: GMC action providing the data
        :param gmc_data: Received GMC data in the desired language
                         (list of data)
        :param gmc_english_data: Received GMC data in English (list of data)
        :return: the translation, or None when GMC data doesn't have the term
                 or when it can't be told which value translates it
        """
        field_path = field_name.split(".")
        field_mappings = gmc_action.mapping_id.json_spec_ids
        for field_part in field_path:
            field_mappings = field_mappings.filtered(
                lambda m, _field_part=field_part: m.field_name == _field_part
                or m.relational_field_id.name == _field_part
            )
            keys_to_keep = field_mappings.mapped("json_name")
            gmc_data = self._filter_gmc_data(gmc_data, keys_to_keep)
            gmc_english_data = self._filter_gmc_data(gmc_english_data, keys_to_keep)
            if field_mappings.filtered("sub_mapping_id"):
                field_mappings = field_mappings.mapped("sub_mapping_id.json_spec_ids")
            else:
                break

        translations = {
            translation
            for english, translation in self._pair_gmc_values(
                gmc_english_data, gmc_data
            )
            if english == gmc_term
        }
        if len(translations) == 1:
            return translations.pop()
        _logger.info(
            'No translation of the English term "%s" can be told apart in the '
            "data received from GMC: %s",
            gmc_term,
            str(gmc_english_data),
        )
        return None

    @classmethod
    def _pair_gmc_values(cls, english_data, translated_data):
        """
        Pair the English values received from GMC with the values received
        in another language, following the structure of the data: the values
        of a same key go together, and the records of a list go together in
        their order. GMC sorts a list of terms (the activities of a project...)
        by its text in each language, so only a list of one term can be paired.

        :return: list of (English value, translated value)
        """
        if isinstance(english_data, dict) and isinstance(translated_data, dict):
            return [
                pair
                for key, english in english_data.items()
                if key in translated_data
                for pair in cls._pair_gmc_values(english, translated_data[key])
            ]
        if isinstance(english_data, list | tuple) and isinstance(
            translated_data, list | tuple
        ):
            if len(english_data) != len(translated_data):
                return []
            records = all(isinstance(item, dict) for item in english_data)
            if len(english_data) > 1 and not records:
                return []
            return [
                pair
                for english, translation in zip(
                    english_data, translated_data, strict=True
                )
                for pair in cls._pair_gmc_values(english, translation)
            ]
        if isinstance(english_data, dict | list | tuple) or isinstance(
            translated_data, dict | list | tuple
        ):
            return []
        return [(english_data, translated_data)]

    def _filter_gmc_data(self, gmc_data, keys_to_keep):
        """
        Utility for extracting values from JSON data from GMC.
        The data itself can be recursive lists and dictionaries, so the filtering
        process needs to find the keys inside the complex structure.

        :param gmc_data: JSON dict values or list of dicts.
        :param keys_to_keep: list of keys found in gmc_data
        :return: filtered list of dicts that contain given keys.
        """
        res = list()
        if not isinstance(gmc_data, list):
            gmc_data = [gmc_data]
        for item in gmc_data:
            if isinstance(item, dict):
                extract = dict()
                for key, value in item.items():
                    if key in keys_to_keep:
                        extract[key] = value
                    elif isinstance(value, list | dict):
                        res.extend(self._filter_gmc_data(value, keys_to_keep))
                if extract:
                    res.append(extract)
        return res
