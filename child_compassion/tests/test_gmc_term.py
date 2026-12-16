from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

CONNECTOR = (
    "odoo.addons.child_compassion.models.compassion_mapped_model.OnrampConnector"
)


@tagged("post_install", "-at_install")
class TestGmcTerm(TransactionCase):
    """Review and translation of the terms received from GMC"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("es_ES")
        # The terms are translated in the test language only
        cls.env["res.lang.compassion"].search([("translatable", "=", True)]).write(
            {"translatable": False}
        )
        cls.env["res.lang.compassion"].create(
            {
                "name": "T3175 Spanish",
                "code_iso": "t3175",
                "translatable": True,
                "lang_id": cls.env.ref("base.lang_es").id,
            }
        )
        cls.term_obj = cls.env["compassion.gmc.term"]
        cls.reviewer = new_test_user(
            cls.env,
            login="t3175_reviewer",
            groups="base.group_user,child_compassion.group_sponsorship",
        )
        cls.hobby_new = cls.env["child.hobby"].create({"name": "T3175 Kite flying"})
        cls.hobby_translated = cls.env["child.hobby"].create({"name": "T3175 Juggling"})
        cls.hobby_translated.update_field_translations(
            "value", {"es_ES": "Malabares (revisado)"}
        )
        cls.child = cls.env["compassion.child"].create(
            {
                "global_id": "T3175-G1",
                "local_id": "TT31750001",
                "gender": "F",
                "state": "N",
                "hobby_ids": [(6, 0, (cls.hobby_new | cls.hobby_translated).ids)],
            }
        )

    def setUp(self):
        super().setUp()
        # The descriptions are generated from many child details that the
        # tests don't need: only check that they are generated.
        patcher = patch.object(
            type(self.env["compassion.child.description"]),
            "_generate_all_translations",
        )
        self.generate_description = patcher.start()
        self.addCleanup(patcher.stop)
        # New projects are not geocoded with Google Maps in the tests
        geocode = patch(
            "odoo.addons.child_compassion.models.project_compassion.requests.get"
        )
        geocode.start()
        self.addCleanup(geocode.stop)

    def _create_project(self, fcp_id, **vals):
        """A project, without asking GMC for its details."""
        with patch.object(type(self.env["compassion.project"]), "update_informations"):
            return self.env["compassion.project"].create({"fcp_id": fcp_id, **vals})

    def _row(self, record, field="value"):
        return self.term_obj.search(
            [
                ("res_model", "=", record._name),
                ("res_id", "=", record.id),
                ("res_field", "=", field),
            ]
        )

    def _gender_selection(self, value):
        return (
            self.env["ir.model.fields"]
            ._get("compassion.child", "gender")
            .selection_ids.filtered(lambda s: s.value == value)
        )

    def _gmc_answer(self, url, method):
        """Child details answered by GMC, in English or in Spanish."""
        if "FinalLanguage=T3175 Spanish" in url:
            hobbies = (["Volar cometas"], ["Malabares"])
        elif "FinalLanguage" in url:
            return {"code": 404, "content": {}}
        else:
            hobbies = (["T3175 Kite flying"], ["T3175 Juggling"])
        return {
            "code": 200,
            "content": {
                "BeneficiaryResponseList": [
                    {
                        "Beneficiary_GlobalID": "T3175-G1",
                        "ThingsILike": hobbies[0],
                        "ThingsILikeToDoAge3Plus": hobbies[1],
                    }
                ]
            },
        }

    def _send_summary_of_terms_from_this_test(self):
        """The terms registered before the test were already sent."""
        self.term_obj._mark_all_terms_as_sent()

    def _receive_details(self, connector):
        connector.return_value.send_message.side_effect = self._gmc_answer
        self.child.with_context(queue_job__no_delay=True).details_answer({})

    @patch(CONNECTOR)
    def test_new_term_is_put_in_review_and_translated_by_gmc(self, connector):
        self._receive_details(connector)

        row = self._row(self.hobby_new)
        self.assertEqual(row.state, "to_review")
        self.assertTrue(row.gmc_fetch_done)
        self.assertFalse(row.missing_translation)
        self.assertEqual(
            self.hobby_new.with_context(lang="es_ES").value, "Volar cometas"
        )
        # The translation entered by a user is kept
        self.assertEqual(
            self.hobby_translated.with_context(lang="es_ES").value,
            "Malabares (revisado)",
        )
        # English and Spanish data are asked once
        self.assertEqual(connector.return_value.send_message.call_count, 2)
        # The description is generated again with the new translation
        self.assertEqual(self.generate_description.call_count, 2)

    @patch(CONNECTOR)
    def test_terms_of_a_list_sorted_by_gmc_in_each_language_wait_for_review(
        self, connector
    ):
        """GMC sorts a list of terms by its text in each language: the
        position of a term doesn't give its translation."""
        hobby_other = self.env["child.hobby"].create({"name": "T3175 Archery"})
        self.child.hobby_ids = [(4, hobby_other.id)]

        def gmc_answer(url, method):
            if "FinalLanguage=T3175 Spanish" in url:
                hobbies = ["Tiro con arco", "Volar cometas"]
            elif "FinalLanguage" in url:
                return {"code": 404, "content": {}}
            else:
                hobbies = ["T3175 Kite flying", "T3175 Archery"]
            data = {"Beneficiary_GlobalID": "T3175-G1", "ThingsILike": hobbies}
            return {"code": 200, "content": {"BeneficiaryResponseList": [data]}}

        self.term_obj._sync_terms(self.child)
        connector.return_value.send_message.side_effect = gmc_answer
        self.child._fetch_gmc_term_translations()

        for hobby in self.hobby_new | hobby_other:
            self.assertEqual(
                hobby.with_context(lang="es_ES").value,
                hobby.with_context(lang="en_US").value,
                hobby.name,
            )
            self.assertTrue(self._row(hobby).missing_translation, hobby.name)

    @patch(CONNECTOR)
    def test_term_is_fetched_again_until_every_language_answered(self, connector):
        self.env["res.lang"]._activate_lang("fr_FR")
        self.env["res.lang.compassion"].create(
            {
                "name": "T3175 French",
                "code_iso": "t3175f",
                "translatable": True,
                "lang_id": self.env.ref("base.lang_fr").id,
            }
        )
        # GMC answers in Spanish but fails in French
        with self.assertLogs(
            "odoo.addons.child_compassion.models.compassion_mapped_model",
            level="WARNING",
        ):
            self._receive_details(connector)

        self.assertEqual(
            self.hobby_new.with_context(lang="es_ES").value, "Volar cometas"
        )
        row = self._row(self.hobby_new)
        self.assertTrue(row.missing_translation)
        self.assertFalse(row.gmc_fetch_done)

    @patch(CONNECTOR)
    def test_term_is_fetched_from_gmc_only_once(self, connector):
        self._receive_details(connector)
        # GMC can't translate the new term: it stays missing for the reviewers
        self.hobby_new.update_field_translations("value", {"es_ES": False})
        connector.return_value.send_message.reset_mock()

        self._receive_details(connector)

        connector.return_value.send_message.assert_not_called()
        self.assertTrue(self._row(self.hobby_new).missing_translation)

    @patch(CONNECTOR)
    def test_no_fetch_when_gmc_is_not_available(self, connector):
        connector.return_value.send_message.return_value = {
            "code": 500,
            "content": {},
        }
        with self.assertLogs(
            "odoo.addons.child_compassion.models.compassion_mapped_model",
            level="WARNING",
        ):
            self.child.with_context(queue_job__no_delay=True).details_answer({})

        row = self._row(self.hobby_new)
        self.assertFalse(row.gmc_fetch_done)
        self.assertTrue(row.missing_translation)
        self.assertEqual(self.generate_description.call_count, 1)

    def test_reviewer_translates_term_and_selection_label(self):
        # The labels may be registered and reviewed already in the database
        child_rows = self.term_obj._sync_terms(self.child)
        child_rows.write({"state": "to_review"})
        child_rows[:1].write({"state": "reviewed"})
        data = self.term_obj.with_user(self.reviewer).get_review_data(
            {
                "owner_model": "compassion.child",
                "owner_id": self.child.id,
                "state": "all",
            }
        )
        rows = data["rows"]
        # The screen of the child counts the terms of the child only
        self.assertEqual(data["to_review_count"], 3)
        self.assertEqual(
            {row["english"] for row in rows},
            # Education level is computed: no grade gives "Not Enrolled"
            {"T3175 Kite flying", "T3175 Juggling", "Female", "Not Enrolled"},
        )
        by_english = {row["english"]: row for row in rows}
        self.assertEqual(by_english["T3175 Kite flying"]["missing"], ["es_ES"])
        self.assertEqual(
            by_english["T3175 Juggling"]["translations"],
            {"es_ES": "Malabares (revisado)"},
        )

        hobby_row = self.term_obj.browse(by_english["T3175 Kite flying"]["id"])
        result = hobby_row.with_user(self.reviewer).set_translation(
            "es_ES", " Volar cometas "
        )
        self.assertEqual(result["missing"], [])
        self.assertEqual(
            self.hobby_new.with_context(lang="es_ES").value, "Volar cometas"
        )
        self.assertEqual(
            self.hobby_new.with_context(lang="en_US").value, "T3175 Kite flying"
        )

        gender_row = self.term_obj.browse(by_english["Female"]["id"])
        # The labels are already in the cache of the worker
        self.env["compassion.child"].with_context(lang="es_ES").fields_get(["gender"])
        gender_row.with_user(self.reviewer).set_translation("es_ES", "Niña")
        # Saving a label doesn't reload the models of all workers
        self.assertFalse(self.env.registry.registry_invalidated)
        labels = dict(
            self.env["compassion.child"]
            .with_context(lang="es_ES")
            .fields_get(["gender"])["gender"]["selection"]
        )
        self.assertEqual(labels["F"], "Niña")

        hobby_row.with_user(self.reviewer).action_validate()
        self.assertEqual(hobby_row.state, "reviewed")
        self.assertEqual(hobby_row.reviewed_by_id, self.reviewer)

        hobby_row.with_user(self.reviewer).action_reset_to_review()
        self.assertEqual(hobby_row.state, "to_review")
        self.assertFalse(hobby_row.reviewed_by_id)

    def test_reviewer_cannot_change_what_a_term_points_at(self):
        row = self.term_obj._sync_terms(self.child).filtered(
            lambda r: r.res_model == "child.hobby" and r.res_id == self.hobby_new.id
        )
        with self.assertRaises(AccessError):
            row.with_user(self.reviewer).write(
                {"res_model": "mail.template", "res_field": "subject"}
            )
        self.assertEqual(row.res_model, "child.hobby")
        self.assertEqual(row.res_field, "value")

    @patch(CONNECTOR)
    def test_only_reviewers_ask_gmc_for_translations(self, connector):
        # Other modules let more users read the children, like the portal
        readers = self.env["res.groups"].create({"name": "T3175 Child readers"})
        self.env["ir.model.access"].create(
            {
                "name": "T3175 Child readers",
                "model_id": self.env["ir.model"]._get_id("compassion.child"),
                "group_id": readers.id,
                "perm_read": True,
            }
        )
        user = new_test_user(self.env, login="t3175_reader", groups="base.group_user")
        user.groups_id |= readers

        with self.assertRaises(AccessError):
            self.child.with_user(user).fetch_translations()
        connector.return_value.send_message.assert_not_called()

    @patch(CONNECTOR)
    def test_gmc_failure_for_one_child_does_not_stop_the_others(self, connector):
        broken_child = self.env["compassion.child"].create(
            {"global_id": "T3175-G2", "local_id": "TT31750002", "state": "N"}
        )

        def gmc_answer(url, method):
            if "T3175-G2" in url:
                raise ConnectionError("GMC is not reachable")
            return self._gmc_answer(url, method)

        connector.return_value.send_message.side_effect = gmc_answer
        with self.assertLogs(
            "odoo.addons.child_compassion.models.compassion_mapped_model",
            level="ERROR",
        ):
            (broken_child | self.child)._fetch_gmc_term_translations()

        self.assertEqual(
            self.hobby_new.with_context(lang="es_ES").value, "Volar cometas"
        )
        self.assertTrue(self._row(self.hobby_new).gmc_fetch_done)

    @patch(CONNECTOR)
    def test_gmc_change_of_a_reviewed_term_is_reviewed_again(self, connector):
        self.term_obj._sync_terms(self.child)
        row = self._row(self.hobby_new)
        row.write({"state": "reviewed"})
        connector.return_value.send_message.side_effect = self._gmc_answer

        self.child._fetch_gmc_term_translations()

        self.assertEqual(
            self.hobby_new.with_context(lang="es_ES").value, "Volar cometas"
        )
        self.assertEqual(row.state, "to_review")

    def test_reviewer_updates_the_descriptions_of_the_child_and_its_project(self):
        project = self._create_project("T3175FCP2")
        self.child.project_id = project

        with patch.object(
            type(self.env["compassion.project.description"]),
            "_generate_translation",
            return_value="<p>T3175 project description</p>",
        ):
            action = self.child.with_user(self.reviewer).action_update_descriptions()

        self.assertEqual(self.generate_description.call_count, 1)
        self.assertIn("T3175 project description", project.description_en)
        self.assertEqual(action["params"]["type"], "success")

    def test_project_takes_the_field_office_of_its_fcp_id(self):
        office_obj = self.env["compassion.field.office"]
        office_q7 = office_obj.create({"name": "T3175 Q7", "field_office_id": "Q7"})
        office_q8 = office_obj.create({"name": "T3175 Q8", "field_office_id": "Q8"})
        project = self._create_project("Q70001")
        self.assertEqual(project.field_office_id, office_q7)

        project.fcp_id = "Q80001"

        self.assertEqual(project.field_office_id, office_q8)

    @patch(CONNECTOR)
    def test_text_of_the_project_is_translated_by_gmc(self, connector):
        """A text of the project itself is found at GMC by its English text,
        not by the name of the project."""
        project = self._create_project("T3175FCP", name="T3175 Center")
        project.community_terrain = "Plains/Flat Land"

        def gmc_answer(url, method):
            spanish = "FinalLanguage=T3175 Spanish" in url
            if "FinalLanguage" in url and not spanish:
                return {"code": 404, "content": {}}
            terrain = "Llanura" if spanish else "Plains/Flat Land"
            return {
                "code": 200,
                "content": {
                    "ICPResponseList": [{"ICP_ID": "T3175FCP", "Terrain": terrain}]
                },
            }

        connector.return_value.send_message.side_effect = gmc_answer
        project.fetch_translations()

        self.assertEqual(
            project.with_context(lang="es_ES").community_terrain, "Llanura"
        )
        self.assertEqual(
            project.with_context(lang="en_US").community_terrain, "Plains/Flat Land"
        )

    def test_user_without_sponsorship_rights_cannot_translate(self):
        row = self.term_obj._sync_terms(self.child).filtered(
            lambda r: r.res_id == self.hobby_new.id
        )
        user = new_test_user(self.env, login="t3175_user", groups="base.group_user")
        with self.assertRaises(AccessError):
            row.with_user(user).set_translation("es_ES", "Volar cometas")
        self.assertEqual(
            self.hobby_new.with_context(lang="es_ES").value, "T3175 Kite flying"
        )

    def test_first_sync_marks_translated_terms_as_reviewed(self):
        self.term_obj.search(
            [
                ("res_model", "=", "child.hobby"),
                ("res_id", "in", self.child.hobby_ids.ids),
            ]
        ).unlink()

        lang_obj = self.env["res.lang.compassion"]
        used_lang = lang_obj.create({"name": "T3175 Used", "code_iso": "t3175u"})
        unused_lang = lang_obj.create({"name": "T3175 Unused", "code_iso": "t3175n"})
        self.child.correspondence_language_id = used_lang

        self.term_obj._sync_all_terms(initial=True)

        # Only the languages of consigned or sponsored children are reviewed
        self.assertEqual(self._row(used_lang, "name").state, "to_review")
        self.assertEqual(self._row(used_lang, "name").usage_count, 1)
        self.assertFalse(self._row(unused_lang, "name"))
        self.assertEqual(self._row(self.hobby_translated).state, "reviewed")
        self.assertEqual(self._row(self.hobby_new).state, "to_review")
        gender_row = self._row(self._gender_selection("F"), "name")
        self.assertTrue(gender_row.used_for_child)
        self.assertFalse(gender_row.used_for_project)

    def test_daily_summary_sends_new_terms_to_reviewers(self):
        self.env["res.lang"]._activate_lang("fr_CH")
        self.reviewer.lang = "fr_CH"
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(
            "message_center_compassion.translate_notify_ids", str(self.reviewer.id)
        )
        self._send_summary_of_terms_from_this_test()
        self.term_obj._sync_terms(self.child)

        self.term_obj._notify_new_terms()

        message = self.env["mail.message"].search(
            [("partner_ids", "in", self.reviewer.partner_id.ids)]
        )
        self.assertEqual(len(message), 1)
        # The reviewer reads the summary in their language
        self.assertEqual(message.subject, "Nouveaux termes GMC à vérifier")
        self.assertIn("T3175 Kite flying", message.body)
        self.assertIn("action-child_compassion.action_gmc_term_review", message.body)

        # The same terms are not sent again
        self.term_obj._notify_new_terms()
        self.assertEqual(
            self.env["mail.message"].search_count(
                [("partner_ids", "in", self.reviewer.partner_id.ids)]
            ),
            1,
        )

    def test_daily_summary_without_reviewer_logs_an_error(self):
        params = self.env["ir.config_parameter"].sudo()
        params.set_param("message_center_compassion.translate_notify_ids", "")
        self._send_summary_of_terms_from_this_test()
        self.term_obj._sync_terms(self.child)

        with self.assertLogs(
            "odoo.addons.child_compassion.models.gmc_term", level="ERROR"
        ) as logs:
            self.assertFalse(self.term_obj._notify_new_terms())
        self.assertIn("Translate missing GMC values", logs.output[0])
