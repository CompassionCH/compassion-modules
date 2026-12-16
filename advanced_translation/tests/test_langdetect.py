from langdetect import DetectorFactory

from odoo.tests.common import TransactionCase


class TestLangdetect(TransactionCase):
    def test_polish_letter_is_detected(self):
        """A letter in Polish gets the Polish letter language."""
        # The detection draws samples at random.
        self.addCleanup(setattr, DetectorFactory, "seed", DetectorFactory.seed)
        DetectorFactory.seed = 0
        polish = self.env.ref("advanced_translation.lang_compassion_polish")
        detected = self.env["langdetect"].detect_language(
            "Kochana Mario, dziękuję Ci za Twój piękny list i rysunek. Modlę się"
            " za Ciebie i za Twoją rodzinę każdego dnia."
        )
        self.assertEqual(detected, polish)
        self.assertEqual(polish.code_iso, "pol")
        self.assertEqual(polish.lang_id, self.env.ref("base.lang_pl"))
