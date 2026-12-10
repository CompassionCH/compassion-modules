## Translate the terms received from GMC

The child and project dossiers use terms received from GMC (hobbies,
household duties, church activities, education level...). When a child
or a project brings a new term, Odoo asks GMC for its translations in a
background job and puts the term in review.

- Open Sponsorship/Configuration/GMC Terms to see the terms to review,
  with one column per language. Missing translations are highlighted.
  A translation is saved when leaving its cell; Enter goes to the next
  term. Validate a term once its translations are correct.
- The "Terms to review" button of a child or a project shows only the
  terms of its dossier, with a button to fetch their translations from
  GMC again. From a child, "Update child description" generates again
  the descriptions of the child and of its project with the current
  translations: the descriptions don't change when a term is edited.
- The translations entered by users are kept: GMC only fills the
  translations that are missing.
- GMC doesn't translate a term that it sends in a list with other
  terms (the activities of a project...): GMC sorts such a list by its
  text in each language, so the translation of each term can't be told
  apart. These terms wait for a translation from a reviewer.
