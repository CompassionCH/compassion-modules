# Copyright 2026 Compassion CH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
# pylint: disable=C8101
{
    "name": "Compassion Backend Theme",
    "summary": "Quiet Compassion colours for the standard Odoo backend",
    "version": "18.0.1.0.0",
    "development_status": "Beta",
    "category": "Compassion",
    "website": "https://github.com/CompassionCH/compassion-modules",
    "author": "Compassion CH",
    "license": "AGPL-3",
    "installable": True,
    "depends": ["web"],
    "assets": {
        # The public website and the reports also load web._assets_primary_variables:
        # the variables go in the backend bundles so that only the backend changes.
        "web.assets_backend": [
            ("prepend", "compassion_backend_theme/static/src/scss/variables.scss"),
            "compassion_backend_theme/static/src/scss/backend.scss",
        ],
        "web.assets_backend_lazy": [
            ("prepend", "compassion_backend_theme/static/src/scss/variables.scss"),
        ],
    },
}
