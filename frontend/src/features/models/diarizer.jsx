import { useState } from "react"

import { useConsole } from "@/app/use-console"
import { Layout } from "@/components/native/layout"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { DEFAULT_DIARIZER, diarizerNames, selectedDiarizer } from "@/shared/diarization"

import { downloadReason, formatDiskBytes } from "./model-state"

function DiarizerRow({ model, selected }) {
  const { api, chooseDiarizer, refreshStatus, t, lang } = useConsole()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState(null)
  const tabId = `diarizer-${model.id}`
  const name = diarizerNames[model.id]
  const downloading = model.status === "downloading" || pending
  const installed = model.status === "installed"
  const percent = Number.isFinite(model.progress) ? model.progress : undefined
  const message = model.status === "error" ? downloadReason(model, t) : error?.message

  async function install() {
    setPending(true)
    setError(null)
    try {
      await api(`/api/models/diarization/${model.id}`, { method: "POST" })
    } catch (reason) {
      setError(reason)
    } finally {
      await refreshStatus()
      setPending(false)
    }
  }

  return (
    <Layout variant="diarizer-row">
      <label className="diarizer-choice">
        <input type="radio" name="diarizer" value={model.id} checked={selected} onChange={() => chooseDiarizer(model.id)}
          aria-describedby={`${tabId}-description`} />
        <span><strong>{name}</strong></span>
      </label>
      <span className="small">{formatDiskBytes(model.bytes, t, lang)}</span>
      {!installed && <Button type="button" variant="ghost" disabled={downloading} onClick={install}
        aria-label={t("diarization.installModel", { model: name })}>{t("diarization.install")}</Button>}
      <p id={`${tabId}-description`} className="help diarizer-description">
        {t(model.id === DEFAULT_DIARIZER ? "diarization.default" : "diarization.experimental")}
      </p>
      <Layout variant="diarizer-progress">
        {downloading && <progress max="100" value={percent} aria-labelledby={`${tabId}-state`} />}
        <p id={`${tabId}-state`} className={cn("help", message && "error")} role="status">
          {downloading ? [t("state.downloading"), percent == null ? "" : percent + "%"].filter(Boolean).join(" · ")
            : message || t(installed ? "head.downloaded" : "models.notDownloaded")}
        </p>
      </Layout>
    </Layout>
  )
}

export function Diarizer() {
  const { status, preferredDiarizer, t } = useConsole()
  const choices = status?.diarizers?.filter(model => model.available && Object.hasOwn(diarizerNames, model.id))
  const selected = selectedDiarizer(status, preferredDiarizer)
  if (!choices?.length) return null
  return (
    <details id="models-diarizers" className="modelgroup" aria-labelledby="family-diarizers">
      <summary><span id="family-diarizers">{t("diarization.catalog")}</span>
        <Badge variant="secondary" className="family-count" aria-hidden="true">{choices.length}</Badge>
      </summary>
      <fieldset className="diarizer-group">
        <legend className="sr-only">{t("diarization.selection")}</legend>
        {choices.map(model => <DiarizerRow key={model.id} model={model} selected={selected?.id === model.id} />)}
      </fieldset>
    </details>
  )
}
