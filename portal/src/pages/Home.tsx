// "Your hub": the person in the middle, six parts of the Hub around them, joined by lines.
// Pick a node to see what's inside in the panel on the right (decided mockup, H3).

import { useRef, useState } from "react";
import { api, type Me } from "../api";
import { ConnectClaude } from "../connect";
import { OpenInClaude, Status, navigate, useAppOpener, useLoad, usePrefs } from "../ui";

type NodeId = "datasets" | "runs" | "documents" | "pipelines" | "knowledge" | "connection";

// Positions on the canvas, in % (the mockup's layout).
const PLACES: Record<NodeId, [number, number]> = {
  datasets: [22, 18],
  runs: [78, 18],
  documents: [12, 52],
  pipelines: [88, 52],
  knowledge: [24, 85],
  connection: [76, 85],
};
const ORDER: NodeId[] = ["datasets", "runs", "documents", "pipelines", "knowledge", "connection"];

export function Home({ me }: { me?: Me; reloadMe: () => void }) {
  const [sel, setSel] = useState<NodeId>(me && me.claude !== "connected" ? "connection" : me?.context_empty ? "documents" : "datasets");
  const panel = useRef<HTMLElement>(null);
  const pick = (id: NodeId) => {
    setSel(id);
    // On narrow screens the details sit below the list: bring them into view.
    if (window.matchMedia("(max-width: 1100px)").matches) panel.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  const c = me?.counts;
  const label: Record<NodeId, string> = {
    datasets: "Datasets",
    runs: "Runs",
    documents: "Documents",
    pipelines: "Pipelines",
    knowledge: "Knowledge",
    connection: "Connection",
  };
  const line: Record<NodeId, string> = {
    datasets: c ? `${c.datasets} registered` : "…",
    runs: c ? `${c.runs} from Claude` : "…",
    documents: me?.context_empty ? "Context page empty" : c ? `${c.documents} in your space` : "…",
    pipelines: "BSR-tested",
    knowledge: "BSR and core guides",
    connection: me?.claude === "connected" ? "Claude connected" : me?.claude === "waiting" ? "Waiting for Claude" : "Connect Claude",
  };
  const tone: Partial<Record<NodeId, string>> = {
    datasets: c?.datasets_incomplete ? "warn" : c?.datasets ? "ok" : "",
    documents: me?.context_empty ? "warn" : "ok",
    runs: c?.runs ? "ok" : "",
    connection: me?.claude === "connected" ? "ok" : me ? "warn" : "",
  };

  return (
    <div className="home">
      <section className="canvas-wrap dots" aria-label="Your hub">
        <div className="canvas-head">
          <span className="eyebrow">YOUR HUB</span>
          <h1>{me?.user ? `Welcome back, ${me.user}` : "Welcome back"}</h1>
          <p className="muted" style={{ margin: 0 }}>
            Everything Claude can use for you, in one place. Pick a part to see what's inside.
          </p>
        </div>
        <div className="canvas">
          <svg className="links" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
            {ORDER.map((id) => (
              <line key={id} x1="50" y1="50" x2={PLACES[id][0]} y2={PLACES[id][1]} className={sel === id ? "on" : ""} vectorEffect="non-scaling-stroke" />
            ))}
          </svg>
          <div className="you-node">
            <strong>{me?.user ?? "You"}</strong>
            <span className="small muted">Personal space</span>
          </div>
          {ORDER.map((id) => (
            <button
              key={id}
              className="node"
              style={{ left: `${PLACES[id][0]}%`, top: `${PLACES[id][1]}%` }}
              aria-pressed={sel === id}
              onClick={() => pick(id)}
            >
              <span className="n-title">
                <span className={`n-dot ${tone[id] ?? ""}`} aria-hidden="true" />
                {label[id]}
              </span>
              <span className="n-big">{line[id]}</span>
            </button>
          ))}
        </div>
      </section>
      <aside className="detail" aria-label="Details" aria-live="polite" ref={panel}>
        <Panel id={sel} me={me} />
      </aside>
    </div>
  );
}

type Item = { t: string; m: string; d?: string; to?: string };

function Detail(props: {
  title: string;
  blurb: string;
  items?: Item[];
  loading?: React.ReactNode;
  empty?: string;
  action: string;
  onAction: () => void;
  ask: string;
  extra?: React.ReactNode;
}) {
  const { details } = usePrefs();
  return (
    <>
      <h2 style={{ margin: 0, fontSize: 22 }}>{props.title}</h2>
      <p className="muted" style={{ margin: 0 }}>
        {props.blurb}
      </p>
      {props.loading}
      {props.items && !props.items.length && props.empty ? <div className="empty">{props.empty}</div> : null}
      {(props.items ?? []).map((it) => {
        const inner = (
          <>
            <span style={{ fontWeight: 600, overflowWrap: "anywhere" }}>{it.t}</span>
            <span className="i-meta">{it.m}</span>
            {details && it.d ? <span className="i-detail mono">{it.d}</span> : null}
          </>
        );
        return it.to ? (
          <button key={it.t + (it.d ?? "")} className="item" onClick={() => navigate(it.to!)}>
            {inner}
          </button>
        ) : (
          <div key={it.t + (it.d ?? "")} className="item">
            {inner}
          </div>
        );
      })}
      {props.extra}
      <div className="actions" style={{ marginTop: 4 }}>
        <button className="btn primary" onClick={props.onAction}>
          {props.action}
        </button>
        <OpenInClaude prompt={props.ask} />
      </div>
    </>
  );
}

function Panel({ id, me }: { id: NodeId; me?: Me }) {
  if (id === "datasets") return <DatasetsPanel />;
  if (id === "runs") return <RunsPanel />;
  if (id === "documents") return <DocumentsPanel me={me} />;
  if (id === "pipelines") return <PipelinesPanel />;
  if (id === "knowledge") return <KnowledgePanel />;
  return <ConnectionPanel />;
}

function DatasetsPanel() {
  const r = useLoad(api.datasets);
  const rows = r.data?.datasets ?? [];
  return (
    <Detail
      title="Datasets"
      blurb="Pointers to your data on the cluster. CodeSpring never copies it."
      loading={<Status of={r} />}
      items={
        r.data &&
        rows.slice(0, 5).map((d) => ({
          t: d.name,
          m: [d.sample_count ? `${d.sample_count} samples` : null, d.organism, d.card_complete ? null : "needs details"].filter(Boolean).join(" · ") || "No details yet",
          d: [d.id, d.assay].filter(Boolean).join(" · "),
          to: `/data?id=${encodeURIComponent(d.id)}`,
        }))
      }
      empty="None yet. Register a folder so Claude can find and describe it."
      action="Register a dataset"
      onAction={() => navigate("/data?register=1")}
      ask="What's in my newest dataset, and which pipeline fits it?"
    />
  );
}

function RunsPanel() {
  const r = useLoad(api.runs);
  const app = useAppOpener();
  const rows = r.data?.runs ?? [];
  return (
    <>
      <Detail
        title="Runs"
        blurb="Analyses you started from Claude. They run under your own cluster account."
        loading={<Status of={r} />}
        items={
          r.data &&
          rows.slice(0, 5).map((x) => ({
            t: x.project ?? x.run_id,
            m: `${x.state[0].toUpperCase()}${x.state.slice(1)} · ${x.pipeline}`,
            d: x.run_id,
            to: `/runs/${encodeURIComponent(x.run_id)}`,
          }))
        }
        empty="No runs yet. Ask Claude to plan one on a registered dataset."
        action="Open in App"
        onAction={() => void app.open()}
        ask="How is my latest run doing?"
      />
      {app.dialog}
    </>
  );
}

function DocumentsPanel({ me }: { me?: Me }) {
  const r = useLoad(api.docs);
  const docs = r.data?.documents ?? [];
  const items: Item[] = [
    {
      t: "Your context page",
      m: me?.context_empty ? "Empty: fill it in so answers fit your work" : "Claude reads this before personal advice",
      d: "my:context",
      to: "/my-space",
    },
    ...docs.slice(0, 4).map((d) => ({ t: d.name, m: `${d.type} · updated ${d.updated}`, d: d.id, to: `/my-space?doc=${encodeURIComponent(d.id)}` })),
  ];
  return (
    <Detail
      title="Documents"
      blurb="Your protocols and notes. Only you, and Claude working for you, can read them."
      loading={<Status of={r} />}
      items={items}
      action="Upload a document"
      onAction={() => navigate("/my-space?tab=docs")}
      ask="Remember that I use GENCODE M39 for mouse."
    />
  );
}

function PipelinesPanel() {
  const r = useLoad(api.pipelines);
  const rows = r.data?.pipelines ?? [];
  return (
    <Detail
      title="Pipelines"
      blurb="Validated methods Claude can run for you, after you confirm."
      loading={<Status of={r} />}
      items={
        r.data &&
        rows.slice(0, 5).map((p) => ({
          t: p.name ?? p.id,
          m: [p.scope === "bsr" ? "BSR" : p.scope, (p.organisms ?? []).join(", ")].filter(Boolean).join(" · "),
          d: p.id,
        }))
      }
      action="Browse pipelines"
      onAction={() => navigate("/pipelines")}
      ask="Which BSR pipeline fits my data?"
    />
  );
}

function KnowledgePanel() {
  const r = useLoad(() => api.cores(), []);
  const cores = r.data?.cores ?? [];
  return (
    <Detail
      title="Knowledge"
      blurb="Trusted pages Claude reads before it answers: BSR's guidance and the core facilities' shared pages."
      loading={<Status of={r} />}
      items={
        r.data &&
        cores
          .filter((x) => x.shared_pages)
          .slice(0, 5)
          .map((x) => ({ t: x.name, m: `${x.shared_pages} pages`, d: x.id, to: "/knowledge" }))
      }
      action="Browse knowledge"
      onAction={() => navigate("/knowledge")}
      ask="Which reference genome should I use for mouse ATAC-seq?"
    />
  );
}

function ConnectionPanel() {
  const r = useLoad(api.connection);
  return (
    <Detail
      title="Connection"
      blurb="How your Claude reaches CodeSpring, and what it can use on the cluster."
      loading={<Status of={r} />}
      items={r.data?.checks.map((c) => ({ t: c.name, m: `${c.ok ? "Ready" : "Needs attention"} · ${c.detail}` }))}
      extra={r.data ? <div className="item" style={{ cursor: "default" }}><ConnectClaude claude={r.data.claude} /></div> : null}
      action={r.loading ? "Checking…" : "Check now"}
      onAction={r.reload}
      ask="Check my CodeSpring setup."
    />
  );
}
