import { Fragment, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useConsole } from "@/app/use-console";
import { CopyButton } from "@/components/copy-button";
import { Heading, Layout, Paragraph } from "@/components/native/layout";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { cn } from "@/lib/utils";
import { diffTokens } from "./diff.js";
import { COMPARE_STREAM, readComparison } from "./stream.js";
import "./compare.css";

export function Compare({ active }) {
  const { api, status, statusError, heads, catalog, t, lang, page, loadHeads, refreshStatus, subscribe } = useConsole();
  const [selection, setSelection] = useState([]);
  const [file, setFile] = useState(null);
  const [progress, setProgress] = useState(null);
  const [outcome, setOutcome] = useState(null);
  const [error, setError] = useState(null);
  const [stopping, setStopping] = useState(false);
  const [stopError, setStopError] = useState(null);
  const request = useRef(null);
  const submit = useRef(null);
  const stopDialog = useRef(null);
  const stopPending = useRef(false);
  const focusAfterPick = useRef(false);
  const keptRunningInSettings = useRef(false);
  const busy = progress !== null && !outcome && !error;

  const downloaded = heads.filter((head) => head.downloaded);
  const first = downloaded.find((head) => head.id === selection[0]) || downloaded[0];
  const second = downloaded.find((head) => head.id === selection[1] && head !== first) ||
    downloaded.find((head) => head !== first);
  const enabled = status?.compare_enabled === true;
  const changing = ["downloading", "starting"].includes(status?.status);
  const available = enabled && catalog === "ready" && Boolean(second) && !changing;
  const alternate = [first, second].some((head) => head && head.runtime !== "gigastt");
  const durationLimit = Math.min(first?.comparison_max_seconds ?? Infinity, second?.comparison_max_seconds ?? Infinity);
  const hasDurationLimit = Number.isFinite(durationLimit);
  const engine = status?.engine;
  const stopFirst = Boolean(engine?.running && (status?.compare_single_engine || alternate ||
    (engine.runtime && engine.runtime !== "gigastt")));
  const message = !status ? "audio.awaitStatus" : !enabled ? "compare.disabled" : changing ? "compare.engineChanging"
    : catalog === "loading" ? "compare.catalogLoading" : catalog === "error" ? "compare.catalogError"
      : !second ? "compare.weights" : stopFirst ? "compare.stopFirst" : alternate ? "compare.alternateMethod" : "compare.method";

  useEffect(() => {
    function abort() {
      request.current?.abort();
      request.current = null;
    }
    function leavePage() {
      abort();
      setProgress(null);
    }
    window.addEventListener("pagehide", leavePage);
    const unsubscribe = subscribe((event) => {
      if (event.type !== "session-logout") return;
      leavePage();
      setOutcome(null);
      setError(null);
      setFile(null);
    });
    return () => {
      window.removeEventListener("pagehide", leavePage);
      unsubscribe();
      abort();
    };
  }, [subscribe]);

  useEffect(() => {
    if (!active && stopDialog.current?.open) stopDialog.current.close();
    if (page === "settings") keptRunningInSettings.current = Boolean(request.current);
  }, [active, page]);

  useEffect(() => {
    if (status?.compare_enabled === false && !request.current && !keptRunningInSettings.current) {
      setProgress(null);
      setOutcome(null);
      setError(null);
    }
  }, [status?.compare_enabled]);

  useEffect(() => {
    if (focusAfterPick.current) {
      focusAfterPick.current = false;
      if (active && available && !stopFirst && !busy) submit.current?.focus();
    }
  }, [active, available, busy, file, stopFirst]);

  function choose(index, id) {
    const [a, b] = [first?.id, second?.id];
    setSelection(index === 0 ? [id, id === b ? a : b] : [id === a ? b : a, id]);
    setOutcome(null);
    setError(null);
    setProgress(null);
  }

  function chooseFile(event) {
    const picked = event.target.files[0] || null;
    focusAfterPick.current = Boolean(picked);
    setFile(picked);
    setOutcome(null);
    setError(null);
    setProgress(null);
  }

  function cancel() {
    request.current?.abort();
    request.current = null;
    setError({ key: "compare.cancelled" });
    focusAfterPick.current = true;
  }

  async function stop() {
    if (stopPending.current || !stopFirst || !available) return;
    stopPending.current = true;
    setStopping(true);
    setStopError(null);
    try {
      await api("/api/stop", { method: "POST" });
      setError(null);
      setProgress(null);
      focusAfterPick.current = Boolean(file);
    } catch (failure) {
      setStopError(failure);
    } finally {
      await refreshStatus();
      setStopping(false);
      stopPending.current = false;
    }
  }

  async function compare(event) {
    event.preventDefault();
    if (!available || !file || stopFirst || stopping || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    const models = [first, second];
    const form = new FormData();
    form.append("file", file, file.name);
    form.append("variant_a", first.id);
    form.append("variant_b", second.id);
    setProgress({ phase: "upload", models });
    setOutcome(null);
    setError(null);
    try {
      const stream = await api("/api/compare", {
        method: "POST", headers: { Accept: COMPARE_STREAM }, body: form, signal: controller.signal,
      });
      const payload = await readComparison(stream, (next) => {
        if (request.current === controller) setProgress({ ...next, models });
      }, () => controller.abort());
      if (request.current !== controller) return;
      if (payload.type === "error") {
        setError({
          key: payload.error?.code ? "error." + payload.error.code : null,
          message: payload.error?.message || t("error.compare_engine_error"),
          modelIndex: payload.model_index,
          elapsed: payload.elapsed_seconds,
        });
        return;
      }
      const [a, b] = payload.results;
      const same = a.text === b.text;
      setOutcome({ payload, same, changes: same ? null : diffTokens(a.text, b.text) });
    } catch (failure) {
      if (request.current === controller) {
        setError(failure.status ? failure : { key: "error.compare_disconnected" });
        if (failure.key === "error.compare_stop_engine") void refreshStatus();
        void loadHeads();
      }
    } finally {
      if (request.current === controller) {
        request.current = null;
      }
    }
  }

  const stage = outcome ? t(outcome.same ? "compare.same" : outcome.changes ? "compare.diff" : "compare.long") +
    (Number.isFinite(outcome.payload.audio_seconds) ? " · " + t("compare.audio", { value: outcome.payload.audio_seconds.toFixed(2) }) : "")
    : "";
  const canStop = stopFirst && ["ready", "error"].includes(status?.status);
  const activeModel = heads.find((head) => head.id === engine?.variant)?.title || engine?.variant;
  const engineState = status ? t("state." + status.status) : "—";
  return (
    <>
      <section className="compare-service">
        <div className="compare-service-state">
          <strong>{t("status.readiness")}</strong>
          <span data-state={status?.status}>{engineState}</span>
          {engine?.running && activeModel && <span>{activeModel}</span>}
        </div>
        <p role="status" id="compare-availability">{(!status && statusError?.message) || t(message)}</p>
        <a className="textlink" href="#settings" id="compare-settings-link" hidden={!status || enabled}>{t("page.settings")}</a>
        <a className="textlink" href="#models" id="compare-models" hidden={message !== "compare.weights"}>{t("page.models")}</a>
        {message === "compare.catalogError" && <Button type="button" variant="outline" onClick={loadHeads}>{t("head.retry")}</Button>}
        {((available && canStop) || stopping) && (
          <Button type="button" id="compare-stop" variant="outline" disabled={stopping || busy}
            onClick={() => stopDialog.current.showModal()}>{t(stopping ? "compare.stopping" : "compare.stopAction")}</Button>
        )}
        <p className="error" role="status">{stopError && t("status.stopFailed", { reason: stopError.message })}</p>
      </section>
      {createPortal(
        <dialog ref={stopDialog} id="compare-stop-dialog" aria-labelledby="compare-stop-title" aria-describedby="compare-stop-note">
          <Heading level={2} id="compare-stop-title">{t("compare.stopTitle")}</Heading>
          <p id="compare-stop-note">{t("compare.stopNote")}</p>
          <form method="dialog" className="compare-stop-actions">
            <Button type="submit" variant="outline" autoFocus>{t("compare.stopCancel")}</Button>
            <Button type="submit" variant="destructive" onClick={stop}>{t("btn.stop")}</Button>
          </form>
        </dialog>, document.body,
      )}
      <form id="compare-form" className="panel" hidden={!available} onSubmit={compare}>
        <FieldGroup className="selectrow">
          {[[first, "model-a", "compare.first"], [second, "model-b", "compare.second"]].map(([model, id, label], index) => (
            <Field key={id} data-disabled={busy}>
              <FieldLabel htmlFor={id}>{t(label)}</FieldLabel>
              <NativeSelect id={id} value={model?.id ?? ""} disabled={busy} onChange={(event) => choose(index, event.target.value)} required>
                {downloaded.map((head) => <NativeSelectOption key={head.id} value={head.id}>{head.title}</NativeSelectOption>)}
              </NativeSelect>
            </Field>
          ))}
        </FieldGroup>
        <Layout variant="actions compare-controls">
          <label className={cn("filepick", !file && "primary")} id="compare-picker">
            <span id="compare-pick-label">{t(file ? "compare.change" : "btn.file")}</span>
            <Input id="compare-file" type="file" accept="audio/*,.wav,.webm,.opus,.mp3,.ogg,.flac,.m4a" disabled={busy}
              aria-labelledby="compare-pick-label" aria-describedby={hasDurationLimit ? "compare-duration" : undefined}
              onChange={chooseFile} required />
          </label>
          <span className="filename" id="compare-name">{file?.name || t("compare.noFile")}</span>
          <Button ref={submit} type="submit" id="btn-compare" disabled={!available || busy || stopping || !file || stopFirst}>
            {t("compare.run")}
          </Button>
        </Layout>
        {hasDurationLimit && <p id="compare-duration" className="help">{t("compare.alternateDuration", { minutes: durationLimit / 60 })}</p>}
      </form>
      <ComparisonProgress progress={progress} busy={busy} outcome={outcome} error={error} summary={stage} cancel={cancel} t={t} lang={lang} />
      <Layout id="compare-results" variant="panelgrid">
        {outcome?.payload.results.map((result, index) => (
          <ComparisonResult key={result.variant} result={result} change={outcome.changes?.[index]} index={index}
            title={progress?.models.find((head) => head.id === result.variant)?.title || result.variant} t={t} active={active} />
        ))}
      </Layout>
      <Paragraph id="compare-time-note" variant="help" hidden={!outcome}>{t("compare.timing")}</Paragraph>
    </>
  );
}

function ComparisonProgress({ progress, busy, outcome, error, summary, cancel, t, lang }) {
  const [first, second] = progress?.models || [];
  const steps = [
    t("compare.upload"),
    t("compare.prepare"),
    first?.title || t("compare.first"),
    second?.title || t("compare.second"),
  ];
  const modelIndex = error?.modelIndex ?? progress?.model_index;
  const current = [0, 1].includes(modelIndex) ? modelIndex + 2 : progress?.phase === "preparing" ? 1 : 0;
  const cancelled = error?.key === "compare.cancelled";
  const translatedError = error?.key && t(error.key);
  const message = error && (
    translatedError && translatedError !== error.key ? translatedError : error.message
  );
  const elapsed = outcome ? outcome.payload.elapsed_seconds : busy ? progress?.elapsed_seconds : error?.elapsed;
  const timing = [
    Number.isFinite(elapsed) && t("compare.passed", {
      value: new Intl.NumberFormat(lang, { maximumFractionDigits: 1 }).format(elapsed),
    }),
    busy && Number.isFinite(progress?.eta_seconds) && progress.eta_seconds > 0 &&
      t("compare.eta", { value: Math.ceil(progress.eta_seconds) }),
  ].filter(Boolean);
  const stage = outcome ? t("compare.complete")
    : busy && current > 1 ? t("compare.processing", { model: steps[current] })
      : busy ? steps[current] : "";
  return (
    <div className="compare-progress" hidden={!progress && !error && !outcome}>
      <div className="compare-progress-head">
        <div>
          <strong id="compare-stage" role="status">{stage || (cancelled ? message : "")}</strong>
          {error && !cancelled && <p className="error" role="alert">{message}</p>}
          {timing.length > 0 && <p className="compare-timing">{timing.join(" · ")}</p>}
          {summary && <p className="help">{summary}</p>}
        </div>
        {busy && <Button variant="outline" type="button" onClick={cancel}>{t("compare.cancel")}</Button>}
      </div>
      {progress && (
        <ol className="compare-steps" role="list">
          {steps.map((label, index) => {
            const state = outcome || index < current ? "done" : index > current ? "waiting" : error ? "failed" : "active";
            return (
              <li key={index} data-state={state} aria-current={state === "active" ? "step" : undefined}>
                <span>{label}</span>
                <small>{t("compare.step." + (state === "failed" && cancelled ? "cancelled" : state))}</small>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}

function ComparisonResult({ result, change, index, title, t, active }) {
  const target = `comparison-${index}`;
  return (
    <Card className="panel stack">
      <CardHeader>
        <CardDescription>{t(index ? "compare.second" : "compare.first")}</CardDescription>
        <CardTitle><Heading level={2}>{title}</Heading></CardTitle>
      </CardHeader>
      <CardContent className="compare-result-content">
        <code>{result.variant}</code>
        <Paragraph variant="sample" id={target}>
          {change?.length ? change.map(({ text, changed }, ordinal) =>
            changed ? <mark key={ordinal}>{text}</mark> : <Fragment key={ordinal}>{text}</Fragment>
          ) : result.text || t("test.empty")}
        </Paragraph>
        <Paragraph variant="help">{t("compare.elapsed", { value: result.elapsed.toFixed(2) })}</Paragraph>
      </CardContent>
      <CardFooter>
        <CopyButton t={t} target={target} className="copy" value={result.text} active={active} />
      </CardFooter>
    </Card>
  );
}
