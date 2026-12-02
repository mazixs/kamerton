import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChevronRight, RefreshCw } from "lucide-react";
import { useConsole } from "@/app/use-console";
import { Layout, Paragraph } from "@/components/native/layout";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import "./journal.css";

const initialFilters = { category: "all", level: "all", period: "all" };
const PAGE_SIZE = 50;
const options = {
  category: ["all", "deploy", "engine"],
  level: ["all", "info", "warning", "error"],
  period: ["all", "hour", "day"],
};

function JournalEntry({ event, time, duration, modelName, t }) {
  const [expanded, setExpanded] = useState(false);
  const params = event.params || {};
  const key = (event.category === "compare" ? "journal.event." : "event.") + event.code;
  const model = modelName(params.variant);
  const message = t(key, {
    ...params, kind: t("reason." + (params.kind || "other")),
    variant: model || "-", failed: modelName(params.failed) || "-",
    variant_a: modelName(params.variant_a) || "-", variant_b: modelName(params.variant_b) || "-",
  });
  return (
    <li>
      <details onToggle={event => setExpanded(event.currentTarget.open)}>
        <summary>
          <time dateTime={event.at}>{time.format(new Date(event.at))}</time>
          <span className="journal-level" data-level={event.level}>{t("journal." + event.level)}</span>
          <span className="journal-label">
            <ChevronRight className="journal-chevron" aria-hidden="true" size={16} />
            <span>
              <strong>{message === key ? event.code : message}</strong>
              <small>{t("journal." + event.category)}</small>
            </span>
          </span>
        </summary>
        {expanded && <JournalDetails event={event} model={model} modelName={modelName} duration={duration} t={t} />}
      </details>
    </li>
  );
}

function JournalDetails({ event, model, modelName, duration, t }) {
  const params = event.params || {};
  const reasonKey = "error." + params.reason;
  const reason = params.reason && t(reasonKey);
  return (
    <div className="journal-entry-details">
      {event.code === "download.failed" && params.running && <p>{t("event.previous", { running: modelName(params.running) })}</p>}
      <dl>
        {model && <div><dt>{t("journal.model")}</dt><dd>{model}</dd></div>}
        {Number.isFinite(params.elapsed_ms) && <div><dt>{t("journal.duration")}</dt>
          <dd>{duration.format(params.elapsed_ms / 1000)}</dd></div>}
        {reason && reason !== reasonKey && <div><dt>{t("journal.reason")}</dt><dd>{reason}</dd></div>}
        <div><dt>{t("journal.eventCode")}</dt><dd><code>{event.code}</code></dd></div>
        {params.operation_id && <div><dt>{t("journal.operation")}</dt><dd><code>{params.operation_id}</code></dd></div>}
      </dl>
    </div>
  );
}

export function Journal({ active }) {
  const { api, heads, logs, t, lang } = useConsole();
  const [events, setEvents] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const [revision, refresh] = useState(0);
  const [filters, setFilters] = useState(initialFilters);
  const [page, setPage] = useState(0);
  const [view, setView] = useState("events");
  const [follow, setFollow] = useState(true);
  const logArea = useRef(null);

  useEffect(() => {
    if (!active || view !== "events") return;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    api("/api/journal", { signal: controller.signal }).then(result => {
      if (!Array.isArray(result.events)) throw new TypeError("Invalid journal response");
      if (!controller.signal.aborted) setEvents(result.events);
    }).catch(err => {
      if (!controller.signal.aborted) setError(err);
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [active, api, revision, view]);

  useLayoutEffect(() => {
    if (active && view === "logs" && follow && logArea.current) logArea.current.scrollTop = logArea.current.scrollHeight;
  }, [active, follow, logs, view]);

  const after = filters.period === "hour" ? Date.now() - 3_600_000 : filters.period === "day" ? Date.now() - 86_400_000 : 0;
  const date = new Intl.DateTimeFormat(lang, { dateStyle: "long" });
  const time = new Intl.DateTimeFormat(lang, { timeStyle: "medium" });
  const duration = new Intl.NumberFormat(lang, { style: "unit", unit: "second", maximumFractionDigits: 1 });
  const filtered = (events || []).filter(event => {
    const at = Date.parse(event.at);
    return Number.isFinite(at) && at >= after &&
      (filters.category === "all" || filters.category === event.category) &&
      (filters.level === "all" || filters.level === event.level);
  });
  const count = filtered.length;
  const pages = Math.ceil(count / PAGE_SIZE);
  const current = Math.min(page, Math.max(0, pages - 1));
  const groups = new Map();
  for (const event of filtered.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE)) {
    const day = date.format(new Date(event.at));
    if (!groups.has(day)) groups.set(day, []);
    groups.get(day).push(event);
  }
  const modelName = id => id && (heads.find(head => head.id === id)?.title || id);
  const categories = events?.some(event => event.category === "compare") || filters.category === "compare"
    ? [...options.category, "compare"] : options.category;
  const note = error ? t("journal.loadFailed") : (loading || !events ? t("state.loading") :
    count ? t("journal.count", { count }) : t("journal.empty"));

  return (
    <div className="journal-workspace">
      <div className="journal-view" role="group" aria-label={t("journal.view")}>
        <Button type="button" variant={view === "events" ? "default" : "outline"} aria-pressed={view === "events"}
          aria-controls="journal-events-panel" onClick={() => setView("events")}>{t("journal.recent")}</Button>
        <Button type="button" variant={view === "logs" ? "default" : "outline"} aria-pressed={view === "logs"}
          aria-controls="tech-logs" onClick={() => setView("logs")}>{t("journal.logs")}</Button>
      </div>
      <section id="journal-events-panel" hidden={view !== "events"} aria-label={t("journal.recent")}>
        <div className="panel journal-events-panel">
          <div className="journal-filters">
            {Object.entries({ ...options, category: categories }).map(([filter, values]) => (
              <Field className="field" key={filter}>
                <FieldLabel htmlFor={"journal-" + filter}>{t("journal." + filter)}</FieldLabel>
                <NativeSelect id={"journal-" + filter} value={filters[filter]}
                  onChange={event => {
                    setFilters({ ...filters, [filter]: event.target.value });
                    setPage(0);
                  }}>
                  {values.map(value => <NativeSelectOption key={value} value={value}>{t("journal." + value)}</NativeSelectOption>)}
                </NativeSelect>
              </Field>
            ))}
            <Button type="button" variant="outline" aria-disabled={loading} onClick={() => { if (!loading) refresh(n => n + 1); }}>
              <RefreshCw size={16} aria-hidden="true" />{t("journal.refresh")}
            </Button>
          </div>
          <p id="journal-note" className={error ? "error" : "help"} role="status">{note}</p>
          {pages > 1 && <div className="journal-page-picker">
            <NativeSelect aria-label={t("journal.pages")} value={current} onChange={event => setPage(Number(event.target.value))}>
              {Array.from({ length: pages }, (_, index) => (
                <NativeSelectOption key={index} value={index}>{t("journal.range", {
                  first: index * PAGE_SIZE + 1, last: Math.min((index + 1) * PAGE_SIZE, count),
                })}</NativeSelectOption>
              ))}
            </NativeSelect>
          </div>}
          {events?.length > 0 && !count && <Button type="button" variant="ghost" onClick={() => setFilters(initialFilters)}>
            {t("journal.clearFilters")}
          </Button>}
          <div id="journal-events" aria-busy={loading}>
            {[...groups].map(([day, entries]) => (
              <section key={day} className="journal-day">
                <h2>{day}</h2>
                <ol>{entries.map(event => <JournalEntry key={event.id} event={event} time={time} duration={duration}
                  modelName={modelName} t={t} />)}</ol>
              </section>
            ))}
          </div>
        </div>
        <Paragraph variant="help" className="journal-retention">{t("journal.limit")}</Paragraph>
      </section>
      <section id="tech-logs" hidden={view !== "logs"} aria-label={t("journal.logs")}>
        <Layout variant="panel stack">
          <label className="check">
            <input id="log-follow" type="checkbox" checked={follow} onChange={event => setFollow(event.target.checked)} />
            <span>{t("logs.follow")}</span>
          </label>
          {logs.length ? <pre id="logs" ref={logArea} tabIndex={0} aria-label={t("journal.logs")}>{logs.join("\n")}</pre> :
            <Paragraph variant="help">{t("journal.logsEmpty")}</Paragraph>}
        </Layout>
      </section>
    </div>
  );
}
