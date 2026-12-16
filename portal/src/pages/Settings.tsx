// Settings: who you are on the Hub, connection checks, and where your things live.

import { api, type Me } from "../api";
import { ConnectClaude } from "../connect";
import { Status, useLoad, when } from "../ui";

export function Settings({ me }: { me?: Me }) {
  const r = useLoad(api.connection);
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Settings</h1>
          <p className="lede">Your account on the Hub and its connections. Theme and "Show details" are in the top bar.</p>
        </div>
      </div>
      <div className="grid2">
        <section className="card">
          <h2>You</h2>
          <dl className="kv">
            <dt>Cluster account</dt>
            <dd>{me?.user}</dd>
            <dt>Your folders</dt>
            <dd>
              <span className="mono">~/CodeSpring</span> (context page and documents)
            </dd>
            <dt>Results</dt>
            <dd>
              <span className="mono">~/csl_results</span>
            </dd>
            <dt>Hub version</dt>
            <dd className="mono">{me?.version}</dd>
          </dl>
        </section>
        <section className="card">
          <div className="frame-head">
            <h2 style={{ margin: 0 }}>Connection</h2>
            <button className="btn small" onClick={r.reload} disabled={r.loading}>
              Check now
            </button>
          </div>
          <Status of={r} />
          <ul className="list">
            {(r.data?.checks ?? []).map((c) => (
              <li key={c.name} style={{ display: "flex", gap: 10, alignItems: "center", padding: "10px 4px" }}>
                <span className={`dot ${c.ok ? "ok" : "warn"}`} aria-hidden="true" />
                <span style={{ flex: 1 }}>
                  {c.name}
                  <div className="small muted">{c.detail}</div>
                </span>
                <span className="sr-only">{c.ok ? "OK" : "Needs attention"}</span>
              </li>
            ))}
          </ul>
          {r.data ? <p className="small muted">Checked {when(r.data.checked)}</p> : null}
        </section>
      </div>
      <section className="card" id="connect-claude" style={{ marginTop: 20 }}>
        <h2>Connect Claude</h2>
        {r.data ? <ConnectClaude claude={r.data.claude} /> : <Status of={r} />}
      </section>
      <section className="card" style={{ marginTop: 20 }}>
        <h2>Privacy</h2>
        <p className="muted" style={{ margin: 0 }}>
          Your context page and documents are yours: only you, and Claude working for you, read them. BSR sees which Hub tools were used and when,
          never your chats, questions, documents or results. Mark a dataset sensitive and Claude sees summaries only.
        </p>
      </section>
    </>
  );
}
