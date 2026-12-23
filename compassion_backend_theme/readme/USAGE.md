Install the module: there is nothing to configure. Uninstall it to get Odoo's own look
back.

To benefit from it in a view:

- show a status with `widget="badge"` and its `decoration-*` attributes instead of
  colouring the whole row;
- keep one `oe_highlight` or `btn-primary` button per state;
- set no colours or font sizes in the module's own styles. The palette is available as
  `$cp-*` variables in the backend bundles, once the module depends on this one.
