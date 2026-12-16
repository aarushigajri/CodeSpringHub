// Knowledge: search BSR's guidance and the core facilities' shared pages, and read a page.

import { type FormEvent, useState } from "react";
import { api, type CoreInfo, type Hit } from "../api";
import { ErrorNote, Markdown, Status, navigate, useLoad, usePrefs } from "../ui";

export function Knowledge({ initial }: { initial: string | null }) {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [err, setErr] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false);

  const search = async (e: FormEvent) => {
    e.preventDefault();
    if (query.trim().length < 2) return;
    setBusy(true);
    setErr(null);
    try {
      setHits((await api.kbSearch(query.trim())).data.results);
    } catch (e2) {
      setErr(e2 as Error);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Knowledge</h1>
          <p className="lede">BSR's guidance and CSHL core facilities' shared pages. Claude cites these by name when it uses them.</p>
        </div>
      </div>
      <div className="split">
        <section className="card">
          <form onSubmit={search} style={{ display: "flex", gap: 8 }}>
            <input
              style={{ flex: 1, minWidth: 0 }}
              placeholder="e.g. reference genome, sample sheet"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Search knowledge"
            />
            <button className="btn primary" type="submit" disabled={busy}>
              Search
            </button>
          </form>
          {err ? <ErrorNote error={err} /> : null}
          {hits ? (
            <ul className="list" style={{ marginTop: 12 }}>
              {!hits.length ? <li className="muted">No matches.</li> : null}
              {hits.map((h) => (
                <li key={h.id + (h.section ?? "")}>
                  <button className="row-btn" aria-current={initial === h.id} onClick={() => navigate(`/knowledge?id=${encodeURIComponent(h.id)}`)}>
                    <span style={{ minWidth: 0 }}>
                      <strong>{h.title}</strong>
                      {h.section ? <span className="muted"> · {h.section}</span> : null}
                      {h.snippet ? <div className="small muted">{h.snippet}</div> : null}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <Cores />
          )}
        </section>
        <section className="card">{initial ? <PageView id={initial} /> : <p className="muted">Search, or pick a core facility.</p>}</section>
      </div>
    </>
  );
}

function Cores() {
  const r = useLoad(() => api.cores(), []);
  const [open, setOpen] = useState<string | null>(null);
  const cores: CoreInfo[] = r.data?.cores ?? [];
  return (
    <>
      <h2 style={{ marginTop: 16 }}>Core facilities</h2>
      <Status of={r} empty={!cores.length} />
      <ul className="list">
        {cores.map((c) => (
          <li key={c.id}>
            <button className="row-btn" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)}>
              <span style={{ minWidth: 0, flex: 1 }}>
                <strong>{c.name}</strong>
                <div className="small muted">
                  {(c.contacts ?? []).map((p) => p.name).filter(Boolean).join(", ")}
                  {c.shared_pages ? ` · ${c.shared_pages} pages` : ""}
                </div>
              </span>
              {c.on_hub === false ? <span className="chip">starter page</span> : null}
            </button>
            {open === c.id ? <CoreDetail id={c.id} /> : null}
          </li>
        ))}
      </ul>
    </>
  );
}

function CoreDetail({ id }: { id: string }) {
  const r = useLoad(() => api.cores(id), [id]);
  const c = r.data?.cores[0];
  if (!c) return <Status of={r} />;
  return (
    <div style={{ padding: "4px 10px 14px" }}>
      {c.services ? <p className="small">{c.services}</p> : null}
      {c.note ? <p className="small muted">{c.note}</p> : null}
      <ul className="list">
        {(c.pages ?? []).map((p) => (
          <li key={p.id}>
            <button className="row-btn small" onClick={() => navigate(`/knowledge?id=${encodeURIComponent(p.id)}`)}>
              {p.title}
            </button>
          </li>
        ))}
      </ul>
      {c.website ? (
        <a className="small" href={c.website} target="_blank" rel="noopener noreferrer">
          Website
        </a>
      ) : null}
    </div>
  );
}

function PageView({ id }: { id: string }) {
  const r = useLoad(() => api.kbRead(id), [id]);
  const { details } = usePrefs();
  if (!r.data) return <Status of={r} />;
  return (
    <>
      <h2>{r.data.title}</h2>
      {details ? <p className="mono small muted">{r.data.id}</p> : null}
      <Markdown text={r.data.text} />
      {r.data.next_offset !== null ? <p className="small muted">Showing the start of a long page.</p> : null}
    </>
  );
}
