# Copyright 2026 Compassion CH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
import re

from odoo.tests import TransactionCase, tagged

ACTION_BLUE = "#2a5eec"


@tagged("post_install", "-at_install")
class TestAssets(TransactionCase):
    def _compile(self, bundle_name):
        bundle = self.env["ir.qweb"]._get_asset_bundle(bundle_name, js=False)
        css = bundle.css().raw.decode().lower()
        self.assertFalse(bundle.css_errors)
        return css

    def _declaration(self, css, selector, name):
        """Last value of a property in the rules that list exactly this selector."""
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        values = [
            value.strip()
            for selectors, body in re.findall(r"([^{};]+){([^{}]*)}", css)
            if selector in [item.strip() for item in selectors.split(",")]
            for key, value in re.findall(r"([\w-]+)\s*:\s*([^;]+)", body)
            if key == name
        ]
        self.assertTrue(values, f"{selector} does not set {name}")
        return values[-1]

    def test_backend_uses_the_palette(self):
        css = self._compile("web.assets_web")
        for selector, name, expected in (
            (".btn-primary", "--btn-bg", ACTION_BLUE),
            (".btn-secondary", "--btn-bg", "#ffffff"),
            (".o_main_navbar", "background", "#11265e"),
            (".o_form_view .oe_title h1", "font-size", "1.375rem"),
            (
                ".o_field_badge .badge.text-bg-warning",
                "background-color",
                "#fff2ad !important",
            ),
        ):
            with self.subTest(selector=selector):
                self.assertEqual(self._declaration(css, selector, name), expected)

    def test_pivot_uses_the_palette(self):
        css = self._compile("web.assets_backend_lazy")
        focused_cell = (
            ".o_pivot table.o_enable_linking .o_pivot_cell_value:not(.o_empty).focus"
        )
        self.assertEqual(self._declaration(css, focused_cell, "color"), ACTION_BLUE)

    def test_website_and_reports_keep_their_colours(self):
        for bundle_name in ("web.assets_frontend", "web.report_assets_common"):
            with self.subTest(bundle=bundle_name):
                paths = [
                    path
                    for path, *_ in self.env["ir.asset"]._get_asset_paths(
                        bundle_name, {}
                    )
                ]
                self.assertTrue(paths)
                self.assertFalse(
                    [path for path in paths if "compassion_backend_theme" in path]
                )
                self.assertNotIn(ACTION_BLUE, self._compile(bundle_name))
