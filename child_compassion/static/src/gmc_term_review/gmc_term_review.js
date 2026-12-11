/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { Layout } from "@web/search/layout";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { useDebounced } from "@web/core/utils/timing";
import { usePager } from "@web/search/pager_hook";
import { useService } from "@web/core/utils/hooks";

const PAGE_SIZE = 80;
const TERM_MODEL = "compassion.gmc.term";

/**
 * Review screen of the terms received from GMC: one row per term, one
 * column per language. A translation is saved when its cell loses focus.
 */
export class GmcTermReview extends Component {
  static template = "child_compassion.GmcTermReview";
  static components = { Layout };
  static props = { ...standardActionServiceProps };

  setup() {
    this.orm = useService("orm");
    this.actionService = useService("action");
    this.notification = useService("notification");
    const context = this.props.action.context || {};
    // After a reload, the child or the project comes from the URL: its id
    // from the path, its model from the state saved below
    const model =
      context.gmc_term_owner_model || this.props.action.params?.active_model;
    const id = context.gmc_term_owner_id || context.active_id;
    this.owner = model && id ? { id, model } : null;
    if (this.owner) {
      this.props.updateActionState?.({ active_model: model });
    }
    this.state = useState({
      categories: [],
      cellStatus: {},
      fetching: false,
      updatingDescription: false,
      filters: {
        category: "",
        missingOnly: false,
        scope: "all",
        search: "",
        state: this.owner ? "all" : "to_review",
      },
      languages: [],
      limit: PAGE_SIZE,
      loading: true,
      offset: 0,
      rows: [],
      toReviewCount: 0,
      total: 0,
    });
    this.stateFilters = [
      { label: _t("To review"), value: "to_review" },
      { label: _t("Reviewed"), value: "reviewed" },
      { label: _t("All"), value: "all" },
    ];
    // Translations being saved: the actions that read them wait for them
    this.pendingSaves = new Set();
    // Only the answer to the latest load is shown
    this.loadSequence = 0;
    this.debouncedReload = useDebounced(() => this.reload(), 400);
    usePager(() => ({
      limit: this.state.limit,
      offset: this.state.offset,
      onUpdate: ({ offset, limit }) => {
        this.state.offset = offset;
        this.state.limit = limit;
        return this.load();
      },
      total: this.state.total,
    }));
    onWillStart(() => Promise.all([this.load(), this.loadOwnerTitle()]));
  }

  get rowsToReview() {
    return this.state.rows.filter((row) => row.state === "to_review");
  }

  async loadOwnerTitle() {
    // Restored from the URL, the screen has no title: the child or the
    // project gives it, as when its button opens the screen
    if (!this.owner || this.props.action.name) {
      return;
    }
    const action = await this.orm.call(
      this.owner.model,
      "action_open_gmc_terms",
      [[this.owner.id]],
    );
    this.env.config.setDisplayName(action.name);
  }

  async waitForSaves() {
    await Promise.allSettled([...this.pendingSaves]);
  }

  async load() {
    const sequence = ++this.loadSequence;
    this.state.loading = true;
    await this.waitForSaves();
    const filters = this.state.filters;
    const data = await this.orm.call(TERM_MODEL, "get_review_data", [
      {
        category: filters.category,
        limit: this.state.limit,
        missing_only: filters.missingOnly,
        offset: this.state.offset,
        owner_id: this.owner ? this.owner.id : false,
        owner_model: this.owner ? this.owner.model : false,
        scope: filters.scope,
        search: filters.search,
        state: filters.state,
      },
    ]);
    if (sequence !== this.loadSequence) {
      return;
    }
    Object.assign(this.state, {
      categories: data.categories,
      cellStatus: {},
      languages: data.languages,
      loading: false,
      rows: data.rows,
      toReviewCount: data.to_review_count,
      total: data.total,
    });
  }

  reload() {
    this.state.offset = 0;
    return this.load();
  }

  onFilterChange(name, value) {
    this.state.filters[name] = value;
    return this.reload();
  }

  onSearch(value) {
    this.state.filters.search = value.trim();
    this.debouncedReload();
  }

  cellClass(row, lang) {
    const status = this.state.cellStatus[`${row.id}-${lang}`];
    return {
      o_gmc_term_error: status === "error",
      o_gmc_term_missing: row.missing.includes(lang),
      o_gmc_term_saved: status === "saved",
      o_gmc_term_saving: status === "saving",
    };
  }

  async saveTranslation(row, lang, value) {
    const translation = value.trim();
    if (translation === (row.translations[lang] || "")) {
      return;
    }
    const key = `${row.id}-${lang}`;
    this.state.cellStatus[key] = "saving";
    const saving = this.orm.call(TERM_MODEL, "set_translation", [
      [row.id],
      lang,
      translation,
    ]);
    this.pendingSaves.add(saving);
    try {
      Object.assign(row, await saving);
      this.state.cellStatus[key] = "saved";
    } catch (error) {
      this.state.cellStatus[key] = "error";
      throw error;
    } finally {
      this.pendingSaves.delete(saving);
    }
  }

  onKeydown(ev, lang) {
    if (ev.key !== "Enter") {
      return;
    }
    // Enter goes to the same language in the next term, like a spreadsheet
    ev.preventDefault();
    const inputs = [
      ...document.querySelectorAll(
        `.o_gmc_term_review input[data-lang="${lang}"]`,
      ),
    ];
    const next = inputs[inputs.indexOf(ev.target) + (ev.shiftKey ? -1 : 1)];
    if (next) {
      next.focus();
      next.select();
    } else {
      ev.target.blur();
    }
  }

  async validate(rows) {
    const toValidate = rows.filter((row) => row.state === "to_review");
    if (!toValidate.length) {
      return;
    }
    await this.waitForSaves();
    await this.orm.call(TERM_MODEL, "action_validate", [
      toValidate.map((row) => row.id),
    ]);
    for (const row of toValidate) {
      row.state = "reviewed";
    }
    this.state.toReviewCount -= toValidate.length;
  }

  async resetToReview(row) {
    await this.orm.call(TERM_MODEL, "action_reset_to_review", [[row.id]]);
    row.state = "to_review";
    this.state.toReviewCount += 1;
  }

  async fetchFromGmc() {
    this.state.fetching = true;
    try {
      await this.waitForSaves();
      const action = await this.orm.call(
        this.owner.model,
        "fetch_translations",
        [[this.owner.id]],
      );
      this.notification.add(action.params.message, {
        type: action.params.type,
      });
      await this.load();
    } finally {
      this.state.fetching = false;
    }
  }

  async updateDescriptions() {
    this.state.updatingDescription = true;
    try {
      await this.waitForSaves();
      const action = await this.orm.call(
        this.owner.model,
        "action_update_descriptions",
        [[this.owner.id]],
      );
      this.notification.add(action.params.message, {
        type: action.params.type,
      });
    } finally {
      this.state.updatingDescription = false;
    }
  }

  openTerm(row) {
    return this.actionService.doAction(
      {
        res_id: row.res_id,
        res_model: row.res_model,
        target: "new",
        type: "ir.actions.act_window",
        views: [[false, "form"]],
      },
      { onClose: () => this.load() },
    );
  }
}

registry
  .category("actions")
  .add("child_compassion.gmc_term_review", GmcTermReview);
