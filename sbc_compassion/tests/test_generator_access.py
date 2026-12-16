from odoo.tests import TransactionCase


class TestGeneratorAccess(TransactionCase):
    def test_letter_generator_is_private(self):
        generator = self.env["correspondence.s2b.generator"]
        self.assertFalse(
            generator.with_user(self.env.ref("base.public_user")).has_access("read")
        )
