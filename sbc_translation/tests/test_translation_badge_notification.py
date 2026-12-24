##############################################################################
#
#    Copyright (C) 2026 Compassion CH (http://www.compassion.ch)
#    Releasing children from poverty in Jesus' name
#
#    The licence is in the file __manifest__.py
#
##############################################################################
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestTranslationBadgeNotification(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(
            context=dict(cls.env.context, no_upsert=True, tracking_disable=True)
        )
        # Badges of the database would be awarded along with the ones of the test
        cls.env["translation.badge"].search([]).active = False
        partner = cls.env["res.partner"].create(
            {"name": "Badge Sponsor", "country_id": cls.env.ref("base.ch").id}
        )
        # A letter needs a sponsorship. The child is not needed here.
        cls.sponsorship = cls.env["recurring.contract"].create(
            {"partner_id": partner.id, "type": "O"}
        )
        cls.anna = cls._create_translator("Anna Muster", "badge_test_anna")
        cls.bruno = cls._create_translator("Bruno Keller", "badge_test_bruno")
        cls.first_letter, cls.second_letter = cls.env["translation.badge"].create(
            [
                {
                    "name": "First letter",
                    "description": "One letter translated",
                    "badge_type": "count",
                    "threshold": 1,
                },
                {
                    "name": "Second letter",
                    "description": "Two letters translated",
                    "badge_type": "count",
                    "threshold": 2,
                },
            ]
        )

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

    def _approve_letter(self, user):
        """A letter translated by ``user``, then approved by a supervisor."""
        letter = self.env["correspondence"].create(
            {
                "sponsorship_id": self.sponsorship.id,
                "direction": "Supporter To Beneficiary",
            }
        )
        letter.write(
            {
                "new_translator_id": user.translator_id.id,
                "translation_status": "to validate",
            }
        )
        letter.action_approve_translation()

    def _claim(self, user):
        return self.env["translation.user"].with_user(user).claim_new_badges()

    def test_unlocked_badge_is_returned_once(self):
        self._approve_letter(self.anna)

        badges = self._claim(self.anna)
        self.assertEqual(len(badges), 1)
        self.assertEqual(badges[0]["id"], self.first_letter.id)
        self.assertEqual(badges[0]["name"], "First letter")
        self.assertEqual(badges[0]["description"], "One letter translated")
        self.assertTrue(badges[0]["icon_url"])

        self.assertEqual(self._claim(self.anna), [])

    def test_next_badge_is_returned_without_the_previous_one(self):
        self._approve_letter(self.anna)
        self._claim(self.anna)

        self._approve_letter(self.anna)
        self.assertEqual(
            [badge["id"] for badge in self._claim(self.anna)],
            [self.second_letter.id],
        )

    def test_new_evaluation_does_not_notify_again(self):
        self._approve_letter(self.anna)
        self._claim(self.anna)

        self.anna.translator_id._evaluate_badges()
        self.assertEqual(self._claim(self.anna), [])

    def test_claim_only_concerns_the_current_user(self):
        self._approve_letter(self.anna)

        self.assertEqual(self._claim(self.bruno), [])
        self.assertEqual(
            [badge["id"] for badge in self._claim(self.anna)],
            [self.first_letter.id],
        )

    def test_user_who_is_not_a_translator_gets_nothing(self):
        """A manager can read every award, and must not consume them."""
        self._approve_letter(self.anna)
        manager = self.env["res.users"].create(
            {
                "name": "Badge Manager",
                "login": "badge_test_manager",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("sbc_translation.group_manager").id,
                        ],
                    )
                ],
            }
        )

        self.assertEqual(self._claim(manager), [])
        self.assertEqual(len(self._claim(self.anna)), 1)

    def test_translator_cannot_reset_the_notification(self):
        self._approve_letter(self.anna)
        self._claim(self.anna)
        award = self.env["translation.user.badge"].search(
            [("translator_id", "=", self.anna.translator_id.id)]
        )

        with self.assertRaises(AccessError):
            award.with_user(self.anna).write({"notified_date": False})
