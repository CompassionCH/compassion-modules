##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from datetime import timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.service.model import get_public_method
from odoo.tests import TransactionCase, tagged

# All dates are in 2031, far from the letters of a real database.
# Week 13 of 2031 runs from Monday 24 March to Sunday 30 March, and Swiss
# summer time starts that Sunday: the week starts at UTC+1 and ends at UTC+2.
WEEK_13_START_UTC = "2031-03-23 23:00:00"  # Monday 24.03 00:00 in Zurich
WEEK_13_END_UTC = "2031-03-30 21:59:59"  # Sunday 30.03 23:59:59 in Zurich
IN_WEEK_13 = "2031-03-27 10:00:00"


@tagged("post_install", "-at_install")
class TestTranslationLeaderboard(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(
            context=dict(cls.env.context, no_upsert=True, tracking_disable=True)
        )
        partner = cls.env["res.partner"].create(
            {"name": "Leaderboard Sponsor", "country_id": cls.env.ref("base.ch").id}
        )
        # A letter needs a sponsorship. The child is not needed here.
        cls.sponsorship = cls.env["recurring.contract"].create(
            {"partner_id": partner.id, "type": "O"}
        )
        cls.anna = cls._create_translator("Anna Muster", "lb_test_anna")
        cls.bruno = cls._create_translator("Bruno Keller", "lb_test_bruno")
        cls.manager = cls.env["res.users"].create(
            {
                "name": "Leaderboard Manager",
                "login": "lb_test_manager",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            cls.env.ref("base.group_user").id,
                            cls.env.ref("sbc_translation.group_manager").id,
                        ],
                    )
                ],
            }
        )
        cls.Leaderboard = cls.env["translation.leaderboard"]

    @classmethod
    def _create_translator(cls, name, login):
        user = cls.env["res.users"].create(
            {
                "name": name,
                "login": login,
                "lang": "en_US",
                "groups_id": [(6, 0, [cls.env.ref("base.group_portal").id])],
            }
        )
        cls.env["translation.user"].create({"user_id": user.id})
        return user

    def _translate(self, user, done_at):
        """A letter translated by ``user`` and validated at ``done_at`` (UTC)."""
        letter = self.env["correspondence"].create(
            {
                "sponsorship_id": self.sponsorship.id,
                "direction": "Beneficiary To Supporter",
            }
        )
        letter.write(
            {
                "new_translator_id": user.translator_id.id,
                "translation_status": "done",
                "translate_done": done_at,
            }
        )
        return letter

    def _week_13(self):
        """Weekly leaderboard of week 13, created by the cron."""
        self.Leaderboard._cron_refresh_leaderboards()
        return self.Leaderboard.search(
            [
                ("leaderboard_type", "=", "weekly"),
                ("start_at", "=", WEEK_13_START_UTC),
            ]
        )

    def _campaign_badge(self, start, end, name="Summer campaign"):
        return self.env["translation.badge"].create(
            {
                "name": name,
                "badge_type": "campaign",
                "start_date": start,
                "end_date": end,
            }
        )

    # ------------------------------------------------------------------
    # Cron
    # ------------------------------------------------------------------
    def test_cron_method_cannot_be_called_over_rpc(self):
        """The cron writes as superuser: RPC must not reach it."""
        with self.assertRaises(AttributeError):
            get_public_method(self.Leaderboard, "cron_refresh_leaderboards")
        with self.assertRaises(AccessError):
            get_public_method(self.Leaderboard, "_cron_refresh_leaderboards")

    # ------------------------------------------------------------------
    # Period boundaries (Europe/Zurich)
    # ------------------------------------------------------------------
    @freeze_time(IN_WEEK_13)
    def test_sunday_night_letter_counts_in_its_week(self):
        """A letter at 23:30 on Sunday (Zurich) counts in that week, even on
        the night summer time starts. One at 00:30 on Monday does not.
        """
        board = self._week_13()
        self.assertEqual(len(board), 1)
        self.assertEqual(board.state, "live")
        self.assertEqual(board.end_at, fields.Datetime.to_datetime(WEEK_13_END_UTC))

        self._translate(self.anna, "2031-03-30 21:30:00")  # Sunday 23:30
        self._translate(self.bruno, "2031-03-30 22:30:00")  # Monday 00:30

        standings = board.with_user(self.anna).get_standings()
        self.assertEqual(standings["participantCount"], 1)
        self.assertEqual(standings["myRank"], 1)
        self.assertEqual(standings["myScore"], 1)
        bruno_standings = board.with_user(self.bruno).get_standings()
        self.assertIs(bruno_standings["myRank"], False)

    # ------------------------------------------------------------------
    # Ranking
    # ------------------------------------------------------------------
    @freeze_time(IN_WEEK_13)
    def test_tie_is_broken_by_who_reached_the_score_first(self):
        """Same score: the translator who reached it first ranks first, even
        with a higher user id (the last tie-breaker).
        """
        board = self._week_13()
        self._translate(self.anna, "2031-03-25 10:00:00")
        self._translate(self.anna, "2031-03-27 08:00:00")
        self._translate(self.bruno, "2031-03-25 11:00:00")
        self._translate(self.bruno, "2031-03-26 09:00:00")
        self.assertLess(self.anna.id, self.bruno.id)

        self.assertEqual(board.with_user(self.bruno).get_standings()["myRank"], 1)
        self.assertEqual(board.with_user(self.anna).get_standings()["myRank"], 2)

    @freeze_time(IN_WEEK_13)
    def test_anonymous_translator_is_hidden_from_others_only(self):
        board = self._week_13()
        self._translate(self.anna, "2031-03-25 10:00:00")
        self._translate(self.bruno, "2031-03-26 10:00:00")
        self.bruno.leaderboard_visibility = "anonymous"

        seen_by_anna = {
            row["rank"]: row["displayName"]
            for row in board.with_user(self.anna).get_standings()["top"]
        }
        self.assertEqual(seen_by_anna[2], "Anonymous translator")
        self.assertNotEqual(seen_by_anna[1], "Anonymous translator")

        seen_by_bruno = {
            row["rank"]: row
            for row in board.with_user(self.bruno).get_standings()["top"]
        }
        self.assertTrue(seen_by_bruno[2]["isCurrentUser"])
        self.assertNotEqual(seen_by_bruno[2]["displayName"], "Anonymous translator")

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def test_cron_freezes_the_ranking_48_hours_after_the_end(self):
        with freeze_time("2031-04-01 10:00:00"):
            badge = self._campaign_badge("2031-05-01", "2031-05-07")
            board = self.Leaderboard.with_user(self.manager).create(
                {"campaign_id": badge.id}
            )
            self.assertEqual(board.state, "scheduled")
        # Sunday 07.05 23:59:59 in Zurich (UTC+2)
        self.assertEqual(
            board.end_at, fields.Datetime.to_datetime("2031-05-07 21:59:59")
        )

        with freeze_time("2031-05-03 10:00:00"):
            self._translate(self.anna, "2031-05-03 09:00:00")
            self.Leaderboard._cron_refresh_leaderboards()
            self.assertEqual(board.state, "live")

        with freeze_time(board.end_at + timedelta(hours=47)):
            self.Leaderboard._cron_refresh_leaderboards()
            self.assertEqual(board.state, "closing")
            self.assertFalse(board.sudo().entry_ids)

        with freeze_time(board.end_at + timedelta(hours=48)):
            self.Leaderboard._cron_refresh_leaderboards()
            self.assertEqual(board.state, "final")
            entries = board.sudo().entry_ids
            self.assertEqual(entries.mapped("user_id"), self.anna)
            self.assertEqual(entries.rank, 1)
            self.assertEqual(entries.score, 1)
            # Letters validated after the end no longer change the ranking
            self._translate(self.bruno, "2031-05-06 09:00:00")
            standings = board.with_user(self.bruno).get_standings()
            self.assertEqual(standings["participantCount"], 1)
            self.assertIs(standings["myRank"], False)

    # ------------------------------------------------------------------
    # Translation of the campaign name
    # ------------------------------------------------------------------
    @freeze_time("2031-05-03 10:00:00")
    def test_campaign_name_is_sent_in_the_language_of_the_translator(self):
        self.env["res.lang"]._activate_lang("fr_CH")
        badge = self._campaign_badge("2031-05-01", "2031-05-07")
        badge.update_field_translations("name", {"fr_CH": "Campagne d'été"})
        # The manager works in English: the stored name is the English one
        board = (
            self.Leaderboard.with_user(self.manager)
            .with_context(lang="en_US")
            .create({"campaign_id": badge.id})
        )
        self.assertEqual(board.name, "Summer campaign")
        self.assertEqual(board.state, "live")

        as_anna = self.Leaderboard.with_user(self.anna).with_context(lang="fr_CH")
        tabs = {tab["id"]: tab for tab in as_anna.get_available_leaderboards()}
        self.assertEqual(tabs[board.id]["name"], "Campagne d'été")
        standings = as_anna.browse(board.id).get_standings()
        self.assertEqual(standings["name"], "Campagne d'été")

    # ------------------------------------------------------------------
    # Access
    # ------------------------------------------------------------------
    @freeze_time("2031-04-01 10:00:00")
    def test_translator_cannot_edit_a_leaderboard(self):
        # The write right alone: the record rule must not hide a missing ACL
        self.assertFalse(
            self.Leaderboard.with_user(self.anna).check_access_rights(
                "write", raise_exception=False
            )
        )
        # A scheduled board, the only kind a manager may edit: the refusal
        # comes from the access rights (here the read rule first), not from
        # the lifecycle guard of write().
        badge = self._campaign_badge("2031-05-01", "2031-05-07")
        board = self.Leaderboard.with_user(self.manager).create(
            {"campaign_id": badge.id}
        )
        with self.assertRaises(AccessError):
            board.with_user(self.anna).write({"show_inactive_users": True})

    @freeze_time("2031-04-01 10:00:00")
    def test_manager_cannot_edit_the_state_or_the_period(self):
        badge = self._campaign_badge("2031-05-01", "2031-05-07")
        board = self.Leaderboard.with_user(self.manager).create(
            {"campaign_id": badge.id}
        )
        with self.assertRaises(UserError):
            board.with_user(self.manager).write({"state": "final"})
        with self.assertRaises(UserError):
            board.with_user(self.manager).write({"end_at": "2031-06-01 00:00:00"})

    # ------------------------------------------------------------------
    # Link to the campaign badge
    # ------------------------------------------------------------------
    @freeze_time("2031-04-01 10:00:00")
    def test_leaderboard_cannot_be_linked_to_another_badge_type(self):
        """The domain of campaign_id only filters the form: the server must
        refuse a badge that is not a campaign (e.g. sent over RPC), even when
        it has dates.
        """
        volume = self.env["translation.badge"].create(
            {
                "name": "Volume badge",
                "badge_type": "count",
                "threshold": 10,
                "start_date": "2031-05-01",
                "end_date": "2031-05-07",
            }
        )
        with self.assertRaises(ValidationError):
            self.Leaderboard.with_user(self.manager).create({"campaign_id": volume.id})

    @freeze_time("2031-04-01 10:00:00")
    def test_linked_badge_must_stay_a_campaign(self):
        badge = self._campaign_badge("2031-05-01", "2031-05-07")
        self.Leaderboard.with_user(self.manager).create({"campaign_id": badge.id})
        with self.assertRaises(ValidationError):
            badge.with_user(self.manager).write({"badge_type": "count"})
