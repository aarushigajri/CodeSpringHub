// Activity: the person's own history of Hub use, from Claude and from this portal.
// It holds what was used and when (allowlisted inputs), never chat, questions or contents.

import { api } from "../api";
import { Status, useLoad, usePrefs, when } from "../ui";

const LABELS: Record<string, string> = {
  hub_help: "Checked setup",
  hub_open: "Opened a link",
  kb_search: "Searched knowledge",
  kb_read: "Read a knowledge page",
  kb_cores: "Looked up core facilities",
  kb_public_data: "Looked up public data",
  my_search: "Searched your documents",
  my_read: "Read your document",
  my_save: "Saved to your space",
  data_list: "Listed datasets",
  data_describe: "Described a dataset",
  data_preview: "Previewed a dataset",
  data_register: "Updated a dataset card",
  run_catalog: "Looked at pipelines",
  run_questions: "Asked the choices for a run",
  run_plan: "Planned a run",
  run_submit: "Started a run",
  run_status: "Checked runs",
  run_outputs: "Looked at run outputs",
  run_logs: "Read run logs",
  run_control: "Changed a run",
  infer_models: "Looked at models",
  sign_in: "Signed in to the portal",
  context_save: "Saved your context page",
  doc_upload: "Uploaded a document",
  dataset_register: "Registered a dataset",
  dataset_update: "Edited a dataset card",
  app_open: "Opened CodeSpringApp",
};

export function Activity() {
  const r = useLoad(api.activity);
  const { details } = usePrefs();
  const rows = r.data?.events ?? [];
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Activity</h1>
          <p className="lede">
            What you and Claude used, and when. BSR sees the same list (never your chats, questions or file contents).
          </p>
        </div>
        <button className="btn" onClick={r.reload} disabled={r.loading}>
          Refresh
        </button>
      </div>
      <section className="card">
        <Status of={r} empty={!rows.length} emptyText="Nothing yet." />
        {rows.length ? (
          <table className="tbl">
            <thead>
              <tr>
                <th>When</th>
                <th>What</th>
                <th>From</th>
                <th>Result</th>
                {details ? <th>Inputs</th> : null}
              </tr>
            </thead>
            <tbody>
              {rows.map((e, i) => (
                <tr key={`${e.time}-${i}`}>
                  <td className="small">{when(e.time)}</td>
                  <td>{LABELS[e.what] ?? e.what}</td>
                  <td className="small">{e.channel === "portal" ? "Portal" : "Claude"}</td>
                  <td>
                    <span className={`chip ${e.outcome === "ok" ? "ok" : "warn"}`}>{e.outcome === "ok" ? "ok" : (e.error ?? e.outcome)}</span>
                  </td>
                  {details ? <td className="mono small">{Object.keys(e.args).length ? JSON.stringify(e.args) : ""}</td> : null}
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </section>
    </>
  );
}
