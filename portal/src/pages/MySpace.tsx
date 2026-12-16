// My space: the context page (edited here, earlier versions kept) and personal documents.

import { type DragEvent, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api";
import { ErrorNote, Markdown, Status, navigate, useLoad, useLocation, usePrefs } from "../ui";

export function MySpace() {
  const { params } = useLocation();
  const tab = params.get("tab") === "docs" || params.get("doc") ? "docs" : "context";
  return (
    <>
      <div className="page-head">
        <div>
          <h1>My space</h1>
          <p className="lede">Only you and Claude, working for you, read these. BSR never sees their contents.</p>
        </div>
      </div>
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "context"} onClick={() => navigate("/my-space")}>
          Context page
        </button>
        <button role="tab" aria-selected={tab === "docs"} onClick={() => navigate("/my-space?tab=docs")}>
          Documents
        </button>
      </div>
      {tab === "context" ? <ContextEditor /> : <Documents openId={params.get("doc")} />}
    </>
  );
}

function ContextEditor() {
  const r = useLoad(api.context);
  const [text, setText] = useState("");
  const [version, setVersion] = useState("");
  const [preview, setPreview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string; fix?: string } | null>(null);

  useEffect(() => {
    if (r.data) {
      setText(r.data.text);
      setVersion(r.data.version);
    }
  }, [r.data]);

  const dirty = r.data !== undefined && text !== r.data.text;

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const save = async () => {
    setSaving(true);
    setMsg(null);
    try {
      const res = await api.saveContext(text, version);
      setVersion(res.data.version);
      setMsg({ ok: true, text: res.say ?? "Saved." });
      r.reload();
    } catch (e) {
      const err = e instanceof ApiError ? e.error : { message: String(e) };
      setMsg({ ok: false, text: err.message, fix: (err as { fix?: string }).fix });
    } finally {
      setSaving(false);
    }
  };

  if (!r.data) return <Status of={r} />;
  return (
    <section className="card">
      <div className="frame-head">
        <div>
          <h2 style={{ margin: 0 }}>Context page</h2>
          <p className="small muted" style={{ margin: 0 }}>
            Short is best: research area, organisms and systems, usual assays, preferences.
          </p>
        </div>
        <div className="tabs" role="tablist" style={{ margin: 0, border: 0 }}>
          <button role="tab" aria-selected={!preview} onClick={() => setPreview(false)}>
            Write
          </button>
          <button role="tab" aria-selected={preview} onClick={() => setPreview(true)}>
            Preview
          </button>
        </div>
      </div>
      {msg ? (
        msg.ok ? (
          <div className="notice" role="status">
            {msg.text}
          </div>
        ) : (
          <ErrorNote error={{ message: msg.text, fix: msg.fix }} />
        )
      ) : null}
      {preview ? (
        <div className="card" style={{ background: "var(--bg)" }}>
          <Markdown text={text.replace(/<!--[\s\S]*?-->/g, "")} />
        </div>
      ) : (
        <label className="field">
          <span className="sr-only">Context page (Markdown)</span>
          <textarea value={text} onChange={(e) => setText(e.target.value)} spellCheck />
        </label>
      )}
      <div className="actions">
        <button className="btn primary" onClick={save} disabled={!dirty || saving}>
          {saving ? "Saving…" : "Save"}
        </button>
        <button className="btn" onClick={() => r.data && setText(r.data.text)} disabled={!dirty || saving}>
          Undo changes
        </button>
        {msg && !msg.ok ? (
          <button className="btn" onClick={r.reload}>
            Reload
          </button>
        ) : null}
        <span className="small muted" style={{ alignSelf: "center" }}>
          {dirty ? "Unsaved changes" : "Saved"} · {text.length.toLocaleString()} / 50,000 characters
        </span>
      </div>
    </section>
  );
}

function size(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 2 ** 20) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 2 ** 20).toFixed(1)} MB`;
}

function Documents({ openId }: { openId: string | null }) {
  const list = useLoad(api.docs);
  const { details } = usePrefs();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [over, setOver] = useState(false);

  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    setBusy(true);
    setNote(null);
    const done: string[] = [];
    for (const f of Array.from(files)) {
      try {
        const r = await api.upload(f);
        done.push(r.data.name);
      } catch (e) {
        setNote({ ok: false, text: `${f.name}: ${e instanceof ApiError ? e.error.message : String(e)}` });
      }
    }
    if (done.length) setNote({ ok: true, text: `Added ${done.join(", ")}. Claude can read ${done.length > 1 ? "them" : "it"} now.` });
    setBusy(false);
    list.reload();
    if (input.current) input.current.value = "";
  };

  const drop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    void upload(e.dataTransfer.files);
  };

  const docs = list.data?.documents ?? [];
  return (
    <div className="split">
      <section className="card">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={drop}
          className="empty"
          style={{ borderColor: over ? "var(--ac)" : undefined, marginBottom: 14 }}
        >
          <p style={{ margin: "0 0 10px" }}>Drop files here, or</p>
          <button className="btn primary" onClick={() => input.current?.click()} disabled={busy}>
            {busy ? "Uploading…" : "Upload a document"}
          </button>
          <input
            ref={input}
            type="file"
            multiple
            accept=".md,.markdown,.txt,.pdf,.docx"
            hidden
            onChange={(e) => void upload(e.target.files)}
          />
          <p className="small muted" style={{ margin: "10px 0 0" }}>
            Markdown, text, PDF or Word (.docx), up to 20 MB.
          </p>
        </div>
        {note ? <div className={`notice ${note.ok ? "" : "bad"}`}>{note.text}</div> : null}
        <Status of={list} empty={!docs.length} emptyText="No documents yet." />
        <ul className="list">
          {docs.map((d) => (
            <li key={d.id}>
              <button
                className="row-btn"
                aria-current={openId === d.id}
                onClick={() => navigate(`/my-space?doc=${encodeURIComponent(d.id)}`)}
              >
                <span style={{ minWidth: 0, flex: 1 }}>
                  <strong style={{ overflowWrap: "anywhere" }}>{d.name}</strong>
                  <div className="small muted">
                    {d.type} · {size(d.size)} · {d.updated}
                    {details ? <span className="mono"> · {d.id}</span> : null}
                  </div>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <section className="card">{openId ? <DocView id={openId} /> : <p className="muted">Pick a document to read it here.</p>}</section>
    </div>
  );
}

function DocView({ id }: { id: string }) {
  const r = useLoad(() => api.readDoc(id), [id]);
  if (!r.data) return <Status of={r} />;
  return (
    <>
      <h2>{r.data.title}</h2>
      <Markdown text={r.data.text} />
      {r.data.next_offset !== null ? <p className="small muted">Showing the start of a long document.</p> : null}
    </>
  );
}
