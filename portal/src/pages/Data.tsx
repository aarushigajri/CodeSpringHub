// Data: registered datasets, their cards (editable here), and registering a folder with the picker.

import { type FormEvent, useEffect, useState } from "react";
import { ApiError, api, type Dataset, type Folder } from "../api";
import { ErrorNote, OpenInClaude, Status, Warnings, navigate, useLoad, useLocation, usePrefs } from "../ui";

const FIELDS = ["name", "assay", "organism", "sample_count", "description", "sensitivity"] as const;

export function Data() {
  const { params } = useLocation();
  const id = params.get("id");
  const registering = params.get("register") === "1";
  const list = useLoad(api.datasets);
  const rows = list.data?.datasets ?? [];
  const { details } = usePrefs();

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Data</h1>
          <p className="lede">
            Register a folder once and Claude can find it, describe it and run pipelines on it. Files never move.
          </p>
        </div>
        <button className="btn primary" onClick={() => navigate("/data?register=1")}>
          Register a dataset
        </button>
      </div>
      <div className="split">
        <section className="card">
          <h2>Your datasets</h2>
          <Status of={list} empty={!rows.length} emptyText="None yet." />
          <ul className="list">
            {rows.map((d) => (
              <li key={d.id}>
                <button className="row-btn" aria-current={id === d.id} onClick={() => navigate(`/data?id=${encodeURIComponent(d.id)}`)}>
                  <span style={{ minWidth: 0, flex: 1 }}>
                    <strong>{d.name}</strong>
                    <div className="small muted">
                      {[d.assay, d.organism].filter(Boolean).join(" · ") || "No details yet"}
                      {details ? <span className="mono"> · {d.id}</span> : null}
                    </div>
                  </span>
                  {d.shared ? <span className="chip ok">shared by BSR</span> : null}
                  {d.sensitive ? <span className="chip">sensitive</span> : null}
                  {!d.card_complete && !d.shared ? <span className="chip warn">needs details</span> : null}
                </button>
              </li>
            ))}
          </ul>
        </section>
        <section className="card">
          {registering ? (
            <Register
              onDone={(newId) => {
                list.reload();
                navigate(`/data?id=${encodeURIComponent(newId)}`);
              }}
            />
          ) : id ? (
            <DatasetView id={id} onChanged={list.reload} />
          ) : (
            <p className="muted">Pick a dataset, or register a new one.</p>
          )}
        </section>
      </div>
    </>
  );
}

/** What to ask Claude to start a run: the best-fitting pipeline by name, else which one fits. */
function runPrompt(id: string, pipelines: { id: string; name?: string }[]) {
  const p = pipelines[0];
  return p ? `Plan a ${p.name ?? p.id} run on ${id}.` : `Which BSR pipeline fits ${id}, and can we run it?`;
}

function DatasetView({ id, onChanged }: { id: string; onChanged: () => void }) {
  const r = useLoad(() => api.dataset(id), [id]);
  const [editing, setEditing] = useState(false);
  const { details } = usePrefs();
  if (!r.data) return <Status of={r} />;
  const { card, missing, files, pipelines, runs } = r.data;
  const byType = (files.by_type ?? {}) as Record<string, { count: number; size: string }>;
  return (
    <>
      <div className="frame-head">
        <h2 style={{ margin: 0 }}>{card.name}</h2>
        {card.shared ? (
          <span className="chip ok">shared by BSR</span>
        ) : (
          <button className="btn small" onClick={() => setEditing(!editing)}>
            {editing ? "Close" : "Edit card"}
          </button>
        )}
      </div>
      {details ? <p className="mono small muted">{card.id}</p> : null}
      <Warnings list={r.reply?.warnings} />
      {card.shared ? <p className="small muted">BSR's example for everyone: run pipelines on it from Claude; only BSR changes its card.</p> : null}
      {missing.length && !card.shared ? <div className="notice warn">Missing on the card: {missing.join(", ")}. Claude can help fill these in.</div> : null}
      {editing && !card.shared ? (
        <CardForm
          card={card}
          onSaved={() => {
            setEditing(false);
            r.reload();
            onChanged();
          }}
        />
      ) : (
        <dl className="kv">
          <dt>Assay</dt>
          <dd>{card.assay ?? "—"}</dd>
          <dt>Organism</dt>
          <dd>{card.organism ?? "—"}</dd>
          <dt>Samples</dt>
          <dd>{card.sample_count ?? "—"}</dd>
          <dt>Description</dt>
          <dd>{card.description ?? "—"}</dd>
          <dt>Sensitivity</dt>
          <dd>{card.sensitivity === "sensitive" ? "Sensitive: Claude sees summaries only" : "Standard"}</dd>
          <dt>Registered</dt>
          <dd>{card.added ?? "—"}</dd>
        </dl>
      )}
      <h3 style={{ marginTop: 22 }}>Files</h3>
      <p className="small muted" style={{ marginTop: 0 }}>
        {Number(files.files ?? 0)} file{Number(files.files ?? 0) === 1 ? "" : "s"}, {String(files.total_size ?? "")}
        {files.complete === false ? " (counted the first part only)" : ""}
      </p>
      <table className="tbl">
        <thead>
          <tr>
            <th>Type</th>
            <th>Files</th>
            <th>Size</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(byType).map(([t, v]) => (
            <tr key={t}>
              <td>{t}</td>
              <td>{v.count}</td>
              <td>{v.size}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {pipelines.length ? (
        <>
          <h3 style={{ marginTop: 22 }}>Pipelines that fit</h3>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {pipelines.map((p) => (
              <span key={p.id} className="chip ok">
                {p.name ?? p.id}
              </span>
            ))}
          </div>
        </>
      ) : null}
      {runs.length ? (
        <>
          <h3 style={{ marginTop: 22 }}>Runs on this dataset</h3>
          <ul className="list">
            {runs.map((x) => (
              <li key={x.run_id}>
                <button className="row-btn" onClick={() => navigate(`/runs/${encodeURIComponent(x.run_id)}`)}>
                  {x.run_id} <span className="muted small">{x.pipeline}</span>
                </button>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      <div className="actions" style={{ marginTop: 18 }}>
        <OpenInClaude primary label="Run a pipeline on this" prompt={runPrompt(card.id, pipelines)} />
        <OpenInClaude label="Check the reads" prompt={`Check the reads in ${card.id}.`} />
      </div>
    </>
  );
}

function CardForm({ card, onSaved }: { card: Dataset; onSaved: () => void }) {
  const [form, setForm] = useState<Record<string, string>>(() =>
    Object.fromEntries(FIELDS.map((f) => [f, card[f] === null || card[f] === undefined ? "" : String(card[f])])),
  );
  const [err, setErr] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const changed: Record<string, unknown> = {};
    for (const f of FIELDS) {
      const before = card[f] === null || card[f] === undefined ? "" : String(card[f]);
      if (form[f] !== before && form[f] !== "") changed[f] = f === "sample_count" ? Number(form[f]) : form[f];
    }
    if (!Object.keys(changed).length) return onSaved();
    setBusy(true);
    setErr(null);
    try {
      await api.updateDataset(card.id, changed);
      onSaved();
    } catch (e2) {
      setErr(e2 as ApiError);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit}>
      {err ? <ErrorNote error={err} /> : null}
      <Fields form={form} setForm={setForm} />
      <div className="actions">
        <button className="btn primary" type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save card"}
        </button>
      </div>
    </form>
  );
}

function Fields({ form, setForm, noName }: { form: Record<string, string>; setForm: (f: Record<string, string>) => void; noName?: boolean }) {
  const set = (k: string) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  return (
    <div className="form-grid">
      {!noName ? (
        <label className="field">
          Name
          <input value={form.name ?? ""} onChange={set("name")} />
        </label>
      ) : null}
      <label className="field">
        Assay
        <input value={form.assay ?? ""} onChange={set("assay")} placeholder="bulk RNA-seq" />
      </label>
      <label className="field">
        Organism
        <input value={form.organism ?? ""} onChange={set("organism")} placeholder="mouse" />
      </label>
      <label className="field">
        Samples
        <input type="number" min={1} value={form.sample_count ?? ""} onChange={set("sample_count")} />
      </label>
      <label className="field" style={{ gridColumn: "1 / -1" }}>
        Description
        <input value={form.description ?? ""} onChange={set("description")} placeholder="CD8 T cells, KO vs WT, 3 compounds" />
      </label>
      <label className="field">
        Sensitivity
        <select value={form.sensitivity || "standard"} onChange={set("sensitivity")}>
          <option value="standard">Standard</option>
          <option value="sensitive">Sensitive (Claude sees summaries only)</option>
        </select>
      </label>
    </div>
  );
}

function Register({ onDone }: { onDone: (id: string) => void }) {
  const [path, setPath] = useState<string | undefined>(undefined);
  const r = useLoad(() => api.folders(path), [path]);
  const [form, setForm] = useState<Record<string, string>>({});
  const [err, setErr] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => setErr(null), [path]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!path) return;
    const fields: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(form)) if (v) fields[k] = k === "sample_count" ? Number(v) : v;
    setBusy(true);
    try {
      const res = await api.register(path, fields);
      onDone(res.data.card.id);
    } catch (e2) {
      setErr(e2 as ApiError);
    } finally {
      setBusy(false);
    }
  };

  const here = r.data;
  return (
    <>
      <h2>Register a dataset</h2>
      <p className="small muted">Pick the dataset's own folder (the one holding its FASTQ or other files). Only folders you can read are shown.</p>
      <div className="card" style={{ background: "var(--bg)" }}>
        <div className="mono small" style={{ overflowWrap: "anywhere", marginBottom: 8 }}>
          {here?.path ?? "Places"}
        </div>
        <Status of={r} />
        <ul className="list" style={{ maxHeight: 320, overflow: "auto" }}>
          {here?.path ? (
            <li>
              <button className="row-btn" onClick={() => setPath(here.parent ?? undefined)}>
                ← {here.parent ? "Up one folder" : "Places"}
              </button>
            </li>
          ) : null}
          {(here?.folders ?? []).map((f: Folder) => (
            <li key={f.path}>
              <button className="row-btn" onClick={() => setPath(f.path)}>
                <span style={{ overflowWrap: "anywhere" }}>{f.name}</span>
              </button>
            </li>
          ))}
          {here?.path && !here.folders.length ? <li className="small muted" style={{ padding: 10 }}>No folders inside.</li> : null}
        </ul>
        {here?.more ? <p className="small muted">Showing the first 500 folders.</p> : null}
      </div>
      {here?.registered_as ? <div className="notice">This folder is already registered as {here.registered_as}.</div> : null}
      {here?.path && !here.registered_as ? (
        <form onSubmit={submit} style={{ marginTop: 16 }}>
          {err ? <ErrorNote error={err} /> : null}
          <p className="small muted">Optional now; you or Claude can fill these in later.</p>
          <Fields form={form} setForm={setForm} />
          <div className="actions">
            <button className="btn primary" type="submit" disabled={busy}>
              {busy ? "Registering…" : "Register this folder"}
            </button>
          </div>
        </form>
      ) : null}
    </>
  );
}
