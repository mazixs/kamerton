import { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/copy-button";
import { Heading, Paragraph } from "@/components/native/layout";
import { Transcript } from "./transcript";
import { transcriptDiarizer, transcriptMetadata, transcriptText } from "./history.js";

const PAGE_SIZE = 5;
const DIARIZER_NAMES = { "nemotron-3": "Nemotron-3 Diarization", "pyannote-titanet": "pyannote 3.0 + TitaNet" };

export function HistoryPanel({ entries, retention, error, page, setPage, t, lang, active }) {
  const [selectedId, setSelectedId] = useState(null);
  const dialog = useRef(null);
  const title = useRef(null);
  const opener = useRef(null);
  const total = Math.max(1, Math.ceil(entries.length / PAGE_SIZE));
  const current = Math.min(page, total - 1);
  const date = new Intl.DateTimeFormat(lang, { dateStyle: "short", timeStyle: "short" });
  const selected = entries.find(({ id }) => id === selectedId);
  const openId = active ? selected?.id : null;

  useLayoutEffect(() => {
    const node = dialog.current;
    if (openId && !node.open) {
      node.showModal();
      node.scrollTop = 0;
      title.current?.focus({ preventScroll: true });
    } else if (!openId && node.open) {
      node.close();
    }
  }, [openId]);

  function close() {
    setSelectedId(null);
    if (active) opener.current?.focus({ preventScroll: true });
    opener.current = null;
  }

  return (
    <section className="dictation-history" aria-labelledby="history-title">
      <Heading level={2} id="history-title">{t("history.title")}</Heading>
      <Paragraph variant="help" id="history-empty">
        {!entries.length && !error && t(retention === "off" ? "history.disabled" : "history.empty")}
      </Paragraph>
      <p className="error help" id="history-error" role="status">{error && t("history.storageFailed")}</p>
      <ul className="history-entries" id="history-entries" role="list">
        {entries.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE).map((entry) => {
          const metadata = transcriptMetadata(entry.result);
          return (
            <li key={entry.id} data-id={entry.id}>
              <button type="button" className="history-entry" aria-haspopup="dialog" onClick={(event) => {
                opener.current = event.currentTarget;
                setSelectedId(entry.id);
              }}>
                <span>
                  <strong>{entry.filename}</strong>
                  <small>{metadata?.model.title || t("history.modelUnknown")}</small>
                </span>
                <time dateTime={new Date(entry.at).toISOString()}>{date.format(entry.at)}</time>
                <ChevronRight className="history-chevron" size={18} aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ul>
      <nav className="history-pages" id="history-pages" aria-label={t("history.pages")} hidden={total <= 1}>
        <Button type="button" variant="ghost" size="sm" id="history-prev" onClick={() => setPage(current - 1)} disabled={current === 0}>{t("history.previous")}</Button>
        <span className="small" id="history-page" role="status">{t("history.page", { current: current + 1, total })}</span>
        <Button type="button" variant="ghost" size="sm" id="history-next" onClick={() => setPage(current + 1)} disabled={current === total - 1}>{t("history.next")}</Button>
      </nav>
      {createPortal(
        <dialog ref={dialog} id="history-dialog" aria-labelledby="history-dialog-title" onClose={close}>
          {selected && <HistoryDetail entry={selected} title={title} date={date} t={t} lang={lang} />}
        </dialog>,
        document.body,
      )}
    </section>
  );
}

function HistoryDetail({ entry, title, date, t, lang }) {
  const metadata = transcriptMetadata(entry.result);
  const settings = metadata?.settings ?? {};
  const diarizer = transcriptDiarizer(entry.result);
  const mode = (value) => value === undefined ? null : t("short." + value);
  const toggle = (value) => value === undefined ? null : t(value ? "short.on" : "short.off");
  const number = new Intl.NumberFormat(lang, { maximumFractionDigits: 2 });
  const details = [
    ["history.model", metadata?.model.title],
    ["opt.punctuation", mode(settings.punctuation)],
    ["opt.itn", mode(settings.itn)],
    ["opt.vad", toggle(settings.vad)],
    ["opt.hotwordsDefault", toggle(settings.hotwords_default)],
    ["opt.boost", settings.hotwords_boost],
    ["history.whisperBeam", settings.whisper_beam_size],
    ["page.glossary", toggle(settings.glossary_prompt)],
    ["history.maxSegment", settings.parakeet_max_segment === undefined ? null :
      t("unit.seconds", { value: settings.parakeet_max_segment })],
    ["history.language", settings.nemotron_language === "auto" ? t("short.auto") : settings.nemotron_language?.toUpperCase()],
    ["history.diarization", diarizer ? DIARIZER_NAMES[diarizer] : toggle(settings.diarization)],
  ].filter(([, value]) => value != null);
  return (
    <>
      <header className="history-dialog-head">
        <div>
          <h2 id="history-dialog-title" tabIndex={-1} ref={title}>{entry.filename}</h2>
          <time dateTime={new Date(entry.at).toISOString()}>{date.format(entry.at)}</time>
        </div>
        <form method="dialog"><Button type="submit" variant="outline">{t("keys.close")}</Button></form>
      </header>
      <div className="history-dialog-body">
        {details.length === 0 ? <p className="help">{t("history.settingsUnknown")}</p> : (
          <dl className="history-metadata">
            {details.map(([label, value]) => (
              <div key={label}><dt>{t(label)}</dt><dd>{typeof value === "number" ? number.format(value) : value}</dd></div>
            ))}
          </dl>
        )}
        <h3>{t("audio.transcript")}</h3>
        <div className="transcript" id="history-dialog-transcript"><Transcript result={entry.result} t={t} /></div>
      </div>
      <footer className="history-dialog-footer">
        {Number.isFinite(entry.result.audio_seconds) && (
          <span className="help">{t("compare.audio", { value: number.format(entry.result.audio_seconds) })}</span>
        )}
        <CopyButton t={t} variant="default" target="history-dialog-transcript" value={transcriptText(entry.result, t)} />
      </footer>
    </>
  );
}
