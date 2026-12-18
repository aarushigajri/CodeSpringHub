// Runs (view only): the list, and one run's progress and logs. Results open in CodeSpringApp's own tab.

import { useState } from "react";
import { api, type RunStatus } from "../api";
import { ErrorNote, OpenInClaude, StateChip, Status, Warnings, navigate, useAppOpener, useLoad, usePrefs, when } from "../ui";

export function Runs() {
  const r = useLoad(api.runs);
  const rows = r.data?.runs ?? [];
  const { details } = usePrefs();
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Runs</h1>
          <p className="lede">Pipelines started from Claude, running under your own cluster account. Results land in your own folder.</p>
        </div>
        <button className="btn" onClick={r.reload} disabled={r.loading}>
          Refresh
        </button>
      </div>
      <section className="card">
        <Status of={r} empty={!rows.length} emptyText="No runs yet. Ask Claude to plan one on a registered dataset." />
        {rows.length ? (
          <table className="tbl">
            <thead>
              <tr>
                <th>Run</th>
                <th>Pipeline</th>
                <th>Dataset</th>
                <th>Started</th>
                <th>State</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((x) => (
                <tr key={x.run_id}>
                  <td>
                    <a
                      href={`/runs/${encodeURIComponent(x.run_id)}`}
                      onClick={(e) => {
                        e.preventDefault();
                        navigate(`/runs/${encodeURIComponent(x.run_id)}`);
                      }}
                    >
                      {x.project ?? x.run_id}
                    </a>
                    {details ? <div className="mono small muted">{x.run_id}</div> : null}
                  </td>
                  <td>{x.pipeline}</td>
                  <td className="small">{x.dataset_id ?? "—"}</td>
                  <td className="small">{when(x.started)}</td>
                  <td>
                    <StateChip state={x.state} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </section>
    </>
  );
}

const VIEWS = [
  ["progress", "Progress"],
  ["logs", "Logs"],
] as const;

/** The question to open Claude with, by how the run stands. */
function runAsk(runId: string, state?: string): { label: string; prompt: string } {
  if (state === "finished" || state === "complete") return { label: "Read the results with Claude", prompt: `Help me read the results of run ${runId}.` };
  if (state === "failed") return { label: "Ask Claude why it failed", prompt: `Why did run ${runId} fail, and how do I fix it?` };
  return { label: "Ask Claude about this run", prompt: `How is run ${runId} doing?` };
}

export function RunPage({ runId, view }: { runId: string; view: string }) {
  const st = useLoad(() => api.run(runId), [runId]);
  const v = VIEWS.some(([k]) => k === view) ? view : "progress";
  const app = useAppOpener();
  return (
    <>
      <div className="page-head">
        <div>
          <h1>{runId}</h1>
          <p className="lede">
            {st.data ? (
              <>
                {st.data.pipeline} · <StateChip state={st.data.state} />
                {st.data.elapsed ? <span className="small"> · {st.data.elapsed}</span> : null}
              </>
            ) : (
              " "
            )}
          </p>
        </div>
        <div className="actions" style={{ marginTop: 0 }}>
          <button className="btn primary" onClick={() => void app.open(runId)}>
            Open results in CodeSpringApp
          </button>
          <OpenInClaude {...runAsk(runId, st.data?.state)} />
          <button className="btn" onClick={st.reload} disabled={st.loading}>
            Refresh
          </button>
        </div>
      </div>
      {app.dialog}
      <div className="tabs" role="tablist">
        {VIEWS.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={v === k} onClick={() => navigate(`/runs/${encodeURIComponent(runId)}?view=${k}`)}>
            {label}
          </button>
        ))}
      </div>
      {st.error ? <ErrorNote error={st.error} /> : null}
      <Warnings list={st.reply?.warnings} />
      {v === "progress" && st.data ? <Progress run={st.data} /> : null}
      {v === "logs" ? <Logs runId={runId} steps={st.data?.steps.map((s) => s.step) ?? []} /> : null}
    </>
  );
}

export function Progress({ run }: { run: RunStatus }) {
  const done = run.steps.filter((s) => s.state === "complete" || s.state === "skipped").length;
  return (
    <section className="card">
      <h2>
        {done} of {run.steps.length} steps done
      </h2>
      <ol className="chain" style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {run.steps.map((s) => {
          const cls = s.state === "complete" || s.state === "skipped" ? "done" : s.state === "running" ? "running" : s.state === "failed" ? "failed" : "";
          return (
            <li key={s.step} className={`step ${cls}`}>
              <div className="s-name">{s.name}</div>
              <div className="small muted">
                {s.state}
                {s.jobs_done + s.jobs_running + s.jobs_failed > 0
                  ? ` · ${s.jobs_done} done${s.jobs_running ? `, ${s.jobs_running} running` : ""}${s.jobs_failed ? `, ${s.jobs_failed} failed` : ""}`
                  : ""}
              </div>
              {s.message ? <div className="small" style={{ color: "var(--bad)", marginTop: 4 }}>{s.message}</div> : null}
            </li>
          );
        })}
      </ol>
      <dl className="kv" style={{ marginTop: 18 }}>
        <dt>Started</dt>
        <dd>{when(run.started) || "—"}</dd>
        <dt>Dataset</dt>
        <dd>{run.dataset_id ?? "—"}</dd>
        <dt>Jobs</dt>
        <dd>
          {run.jobs.done} done, {run.jobs.running} running, {run.jobs.failed} failed
        </dd>
      </dl>
      <p className="small muted" style={{ marginTop: 16 }}>
        To stop, resume or continue a run, ask Claude. The portal shows runs; it doesn't change them.
      </p>
    </section>
  );
}

function Logs({ runId, steps }: { runId: string; steps: string[] }) {
  const [step, setStep] = useState<string | undefined>(undefined);
  const r = useLoad(() => api.logs(runId, step), [runId, step]);
  return (
    <section className="card">
      <div className="frame-head">
        <h2 style={{ margin: 0 }}>Logs</h2>
        <label className="field" style={{ flexDirection: "row", alignItems: "center" }}>
          Step
          <select value={step ?? ""} onChange={(e) => setStep(e.target.value || undefined)}>
            <option value="">Latest problem or newest</option>
            {steps.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
      </div>
      <Status of={r} empty={!!r.data && !r.data.logs.length} emptyText="No logs for this step yet." />
      {(r.data?.logs ?? []).map((l) => (
        <div key={l.file} style={{ marginBottom: 16 }}>
          <div className="small muted mono" style={{ marginBottom: 6 }}>
            {l.file}
            {l.slurm_job ? ` · Slurm job ${l.slurm_job}` : ""}
          </div>
          <pre className="logbox mono">{l.lines.join("\n")}</pre>
        </div>
      ))}
    </section>
  );
}
