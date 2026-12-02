import { Fragment, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CopyButton } from "@/components/copy-button";
import { Heading, Paragraph } from "@/components/native/layout";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";

const PREVIEW_SIZE = 200;
const PAGE_SIZE = 3000;

function excerptEnd(text, start, size) {
  const limit = start + size;
  if (limit >= text.length) return text.length;
  // Prefer a nearby word boundary. Bound the work even for unbroken text.
  for (let end = limit; end > limit - 80; end--) {
    if (/\s/u.test(text[end - 1])) return end;
  }
  const next = text.charCodeAt(limit);
  return next >= 0xdc00 && next <= 0xdfff ? limit - 1 : limit;
}

function Excerpt({ text, change, start, end }) {
  if (!change) return text.slice(start, end);
  const visible = [];
  let offset = 0;
  for (const group of change) {
    const after = offset + group.text.length;
    if (after > start) {
      const part = text.slice(Math.max(start, offset), Math.min(end, after));
      visible.push(group.changed ? <mark key={offset}>{part}</mark> : <Fragment key={offset}>{part}</Fragment>);
    }
    if (after >= end) break;
    offset = after;
  }
  return visible;
}

export function ComparisonResult({ result, change, index, title, t, active }) {
  const target = `comparison-${index}`;
  const text = result.text;
  const previewEnd = excerptEnd(text, 0, PREVIEW_SIZE);
  const dialog = useRef(null);
  const heading = useRef(null);
  const body = useRef(null);
  const [reader, setReader] = useState(null);
  const total = reader ? reader.bounds.length - 1 : 0;

  useEffect(() => {
    if (!active && dialog.current?.open) dialog.current.close();
  }, [active]);

  function open() {
    const bounds = [0];
    while (bounds.at(-1) < text.length) bounds.push(excerptEnd(text, bounds.at(-1), PAGE_SIZE));
    setReader({ bounds, page: 0 });
    dialog.current.showModal();
    heading.current.focus();
  }

  function turn(page) {
    setReader({ ...reader, page });
    body.current.scrollTop = 0;
  }

  return (
    <Card className="panel stack" role="group" aria-labelledby={target + "-title"}>
      <CardHeader>
        <CardDescription>{t(index ? "compare.second" : "compare.first")}</CardDescription>
        <CardTitle><Heading level={2} id={target + "-title"}>{title}</Heading></CardTitle>
      </CardHeader>
      <CardContent className="compare-result-content">
        <div className="compare-result-meta"><code>{result.variant}</code><span>{t("compare.elapsed", { value: result.elapsed.toFixed(2) })}</span></div>
        <div className="compare-result-actions">
          {previewEnd < text.length && <Button type="button" size="sm" variant="outline" aria-haspopup="dialog"
            onClick={open}>{t("compare.readTranscript")}</Button>}
          <CopyButton t={t} target={target} className="copy" value={text} active={active} />
        </div>
        <Paragraph variant="sample" id={target}>
          {text ? <Excerpt text={text} change={change} start={0} end={previewEnd} /> : t("test.empty")}
          {previewEnd < text.length && "…"}
        </Paragraph>
      </CardContent>
      {previewEnd < text.length && createPortal(
        <dialog ref={dialog} className="compare-reader" aria-labelledby={target + "-reader-title"}
          onClose={(event) => { if (!event.currentTarget.open) setReader(null); }}>
          <header>
            <h2 ref={heading} id={target + "-reader-title"} tabIndex={-1}>{title}</h2>
            <form method="dialog"><Button size="sm" variant="outline">{t("keys.close")}</Button></form>
          </header>
          {reader && <>
            <div className="compare-reader-text" ref={body} tabIndex={0} role="region" aria-labelledby={target + "-reader-title"}>
              <Excerpt text={text} change={change} start={reader.bounds[reader.page]} end={reader.bounds[reader.page + 1]} />
            </div>
            {total > 1 && <div className="compare-reader-pages">
              <Button type="button" size="sm" variant="outline" disabled={!reader.page}
                onClick={() => turn(reader.page - 1)}>{t("history.previous")}</Button>
              <NativeSelect size="sm" aria-label={t("compare.transcriptPage")} value={reader.page} onChange={(event) => turn(Number(event.target.value))}>
                {reader.bounds.slice(1).map((_, page) => <NativeSelectOption key={page} value={page}>
                  {t("history.page", { current: page + 1, total })}
                </NativeSelectOption>)}
              </NativeSelect>
              <Button type="button" size="sm" variant="outline" disabled={reader.page === total - 1}
                onClick={() => turn(reader.page + 1)}>{t("history.next")}</Button>
            </div>}
          </>}
        </dialog>, document.body,
      )}
    </Card>
  );
}
