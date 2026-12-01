export const DEFAULT_DIARIZER = "nemotron-3"

export const diarizerNames = {
  "nemotron-3": "Nemotron-3 Diarization",
  "pyannote-titanet": "pyannote 3.0 + TitaNet Small",
}

const storageKey = "kamerton.diarizer"

export function readDiarizerPreference() {
  try {
    const saved = localStorage.getItem(storageKey)
    if (Object.hasOwn(diarizerNames, saved)) return saved
  } catch { /* Хранилище отключено. */ }
  return DEFAULT_DIARIZER
}

export function writeDiarizerPreference(id) {
  try { localStorage.setItem(storageKey, id) } catch { /* Выбор останется во вкладке. */ }
}

export function selectedDiarizer(status, preferred) {
  return status?.diarizers?.find(model => model.id === preferred && model.available)
    ?? status?.diarizers?.find(model => model.id === DEFAULT_DIARIZER && model.available)
}
