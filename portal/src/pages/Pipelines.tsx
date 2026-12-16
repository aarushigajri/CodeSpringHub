// Pipelines: what BSR offers (from csp's catalog), BSR's own first.

import { api } from "../api";
import { Status, useLoad, usePrefs } from "../ui";

export function Pipelines() {
  const r = useLoad(api.pipelines);
  const { details } = usePrefs();
  const rows = r.data?.pipelines ?? [];
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Pipelines</h1>
          <p className="lede">BSR-tested analyses. Claude follows them exactly and runs them under your own account.</p>
        </div>
      </div>
      <Status of={r} empty={!rows.length} emptyText="No pipelines found." />
      <div className="tiles">
        {rows.map((p) => (
          <article key={p.id} className="tile">
            <span className="n-title">{p.name ?? p.id}</span>
            <span className="small muted">
              {[Array.isArray(p.assay) ? p.assay.join(", ") : p.assay, (p.organisms ?? []).join(", ")].filter(Boolean).join(" · ")}
            </span>
            {p.description ? <span className="small">{p.description}</span> : null}
            <span style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: "auto" }}>
              <span className={`chip ${p.scope === "bsr" ? "ok" : ""}`}>{p.scope === "bsr" ? "BSR standard" : p.scope}</span>
              {details ? <span className="chip mono">{p.id}</span> : null}
            </span>
          </article>
        ))}
      </div>
    </>
  );
}
