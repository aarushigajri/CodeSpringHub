// Connect: is Claude using the Hub, and the steps to connect it (`codespring claude` does most of them).

import { useState } from "react";
import { ApiError, api } from "../api";
import type { ClusterClaude, ClusterSetup } from "../api";
import { Copyable, TRY_PROMPT, claudeHeadline } from "../connect";
import { Status, useCopy, useLoad } from "../ui";

const LAUNCHER = "https://github.com/jamesrouse1/CodeSpringLauncher";

export function Connect({ reloadMe }: { reloadMe: () => void }) {
  const r = useLoad(api.connection);
  const c = r.data?.claude;
  const cluster = r.data?.cluster;
  const tryIt = useCopy();
  const head = c ? claudeHeadline(c) : null;
  const check = () => {
    r.reload();
    reloadMe();
  };

  return (
    <div style={{ maxWidth: 820 }}>
      <div className="page-head">
        <div>
          <span className="eyebrow">ONCE PER LAPTOP</span>
          <h1>Connect Claude</h1>
          <p className="lede">
            CodeSpring works inside Claude. Connect Claude Desktop once on each laptop, and Claude can read CSHL's guidance, your documents and
            data, and run BSR's pipelines for you.
          </p>
        </div>
      </div>

      <section className="card" aria-labelledby="status-title">
        <h2 id="status-title" className="sr-only">
          Status
        </h2>
        <Status of={r} />
        {c && head ? (
          <div style={{ display: "grid", gap: 10 }}>
            <div className="frame-head" style={{ marginBottom: 0 }}>
              <div className="status-line">
                <span className={`dot ${head.tone}`} aria-hidden="true" />
                <strong>{head.text}</strong>
              </div>
              <button className="btn small" onClick={check} disabled={r.loading}>
                {r.loading ? "Checking…" : "Check again"}
              </button>
            </div>
            {c.state === "waiting" ? (
              <p className="muted" style={{ margin: 0 }}>
                Almost there: quit and reopen Claude Desktop, then ask it <em>"{TRY_PROMPT}"</em>{" "}
                <button className="btn small" onClick={() => tryIt.copy(TRY_PROMPT)}>
                  {tryIt.done ? "Copied" : "Copy"}
                </button>
              </p>
            ) : null}
            {c.state === "connected" ? (
              <p className="muted" style={{ margin: 0 }}>
                You're set. On another laptop, run the same command there.
              </p>
            ) : null}
          </div>
        ) : null}
      </section>

      {cluster ? <ClusterCard cluster={cluster} connector={c?.connector ?? "BSR Agent"} onDone={check} /> : null}

      {c ? (
        <>
          <section className="card" aria-labelledby="steps-title" style={{ marginTop: 28 }}>
            <h2 id="steps-title">Connect Claude Desktop</h2>
            <ol className="steps">
              <li>
                <div>
                  <h3>Get the CodeSpring launcher</h3>
                  <p className="muted">
                    Once per laptop, on a Mac or on Windows (in Git Bash). You need the CSHL network or VPN.{" "}
                    <a href={LAUNCHER} target="_blank" rel="noopener noreferrer">
                      Install the launcher
                    </a>
                  </p>
                </div>
              </li>
              <li>
                <div>
                  <h3>Run one command</h3>
                  <p className="muted">In Terminal (Mac) or Git Bash (Windows):</p>
                  <Copyable text={c.launcher_command} label="the command" />
                  <p className="small muted">
                    It sets up sign-in to the cluster without a password, adds <strong>{c.connector}</strong> to Claude Desktop, copies the instruction for
                    the next step, and opens this page.
                  </p>
                </div>
              </li>
              <li>
                <div>
                  <h3>Add the instruction for Claude</h3>
                  <p className="muted">
                    {c.preference_where}. The launcher already copied it; you can also copy it here. It tells Claude to use {c.connector} first for
                    science questions.
                  </p>
                  <Copyable text={c.preference} block label="the instruction" />
                </div>
              </li>
              <li>
                <div>
                  <h3>Restart Claude Desktop</h3>
                  <p className="muted">Quit it fully (not just the window) and open it again. That loads {c.connector}.</p>
                </div>
              </li>
              <li>
                <div>
                  <h3>Try it</h3>
                  <p className="muted">
                    Ask Claude <em>"{TRY_PROMPT}"</em>. This page says Connected once Claude has used the Hub.
                  </p>
                </div>
              </li>
            </ol>
          </section>

          <section className="card" aria-labelledby="changes-title" style={{ marginTop: 28 }}>
            <h2 id="changes-title">What it changes on your laptop</h2>
            <ul className="checks">
              <li>
                <span>
                  An SSH key (<code>~/.ssh/id_ed25519</code>), only if you don't have one yet, added to your cluster account so Claude can sign in
                  without a password.
                </span>
              </li>
              <li>
                <span>
                  A <strong>{c.connector}</strong> entry in Claude Desktop's settings file. Older CodeSpring entries are replaced, so you never
                  have two.
                </span>
              </li>
              <li>
                <span>
                  On a Mac, a small helper (<code>~/.codespring/claude-connect.py</code>) that reconnects after sleep or a network change.
                </span>
              </li>
              <li>
                <span>
                  If you use Claude Code, the same instruction in <code>~/.claude/CLAUDE.md</code>, added once and marked so a re-run updates it.
                  Nothing else in that file changes.
                </span>
              </li>
              <li>
                <span>
                  On the cluster, in your home folder: the <strong>{c.connector}</strong> entry in <code>~/.claude.json</code> and the same instruction
                  in <code>~/.claude/CLAUDE.md</code>, so Claude on the cluster can use the Hub too (see Claude on the cluster above).
                </span>
              </li>
            </ul>
            <p className="small muted">
              To undo: remove {c.connector} in Claude Desktop (Settings, Developer, Edit Config) and delete the line from your Instructions (Settings, Your Claude).
            </p>
          </section>

          <section className="card" aria-labelledby="other-title" style={{ marginTop: 28 }}>
            <h2 id="other-title">Other ways to connect</h2>
            <details>
              <summary>Claude Desktop without the launcher</summary>
              <p className="small muted">
                Needs SSH sign-in to <code>{c.host}</code> without a password (an SSH key) already working. Add this in Settings, Developer, Edit
                Config (<code>claude_desktop_config.json</code>), restart Claude Desktop, and add the instruction as in step 3.
              </p>
              <Copyable text={c.desktop_json} block label="the Claude Desktop settings" />
            </details>
            <details style={{ marginTop: 14 }}>
              <summary>Claude Code</summary>
              <p className="small muted">On your laptop (needs the same SSH key):</p>
              <Copyable text={c.claude_code_laptop} label="the laptop command" />
              <p className="small muted">
                Then add the instruction to <code>~/.claude/CLAUDE.md</code> on your laptop (the launcher does this for you). On the cluster itself,
                use the Set up button under Claude on the cluster.
              </p>
            </details>
            <p className="small muted" style={{ marginTop: 14 }}>
              Claude on the web (claude.ai in a browser) can't connect yet: the Hub runs inside CSHL's network.
            </p>
          </section>

          <section className="card" aria-labelledby="privacy-title" style={{ marginTop: 28 }}>
            <h2 id="privacy-title">Privacy</h2>
            <p className="muted" style={{ margin: 0 }}>
              {c.notice} Claude itself runs under your own Claude account, so what it reads from the Hub becomes part of your chat. Mark a dataset
              sensitive and Claude sees summaries only.
            </p>
          </section>
        </>
      ) : null}
    </div>
  );
}

const CLUSTER_HEAD: Record<ClusterClaude["state"], { tone: "ok" | "warn"; text: string }> = {
  set_up: { tone: "ok", text: "Set up" },
  update: { tone: "warn", text: "Out of date" },
  not_set_up: { tone: "warn", text: "Not set up yet" },
  unreadable: { tone: "warn", text: "Can't read your Claude settings on the cluster" },
};

/** Claude on the cluster: Claude Desktop's Code sessions over SSH, and Claude Code on a login node.
 * They read the cluster's own settings, not the laptop's, so they need their own BSR Agent entry. */
function ClusterCard({ cluster, connector, onDone }: { cluster: ClusterClaude; connector: string; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<ClusterSetup | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const head = CLUSTER_HEAD[cluster.state];
  const run = async () => {
    setBusy(true);
    setErr(null);
    try {
      setDone((await api.setupCluster()).data);
      onDone();
    } catch (e) {
      setErr(e instanceof ApiError ? `${e.error.message} ${e.error.fix ?? ""}` : "Couldn't set it up. Try again, or tell BSR.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="card" aria-labelledby="cluster-title" style={{ marginTop: 28 }}>
      <div className="frame-head" style={{ marginBottom: 0 }}>
        <h2 id="cluster-title" style={{ margin: 0 }}>
          Claude on the cluster
        </h2>
        {cluster.state === "update" || cluster.state === "not_set_up" ? (
          <button className="btn small primary" onClick={run} disabled={busy}>
            {busy ? "Setting up…" : cluster.state === "update" ? "Update" : "Set up"}
          </button>
        ) : null}
      </div>
      <div className="status-line" style={{ marginTop: 10 }}>
        <span className={`dot ${head.tone}`} aria-hidden="true" />
        <strong>
          {head.text}
          {cluster.state === "set_up" && cluster.last_used_ago ? ` · last used the Hub ${cluster.last_used_ago}` : ""}
        </strong>
      </div>
      <p className="muted">
        Code sessions in Claude Desktop that run on the cluster, and Claude Code on a login node, use your settings on the cluster, not your
        laptop's. Set up adds <strong>{connector}</strong> there and the same instruction for Claude. <code>codespring claude</code> does this for
        you too.
      </p>
      {cluster.state === "unreadable" ? (
        <p className="small muted">
          <code>{cluster.config}</code> isn't valid JSON, so the Hub left it alone. Open a Claude Code session on the cluster once, or tell BSR.
        </p>
      ) : null}
      {done ? (
        <p className="small muted" role="status">
          {done.changed ? "Done." : "Already set up; nothing changed."} Start a new Code session (sessions already open keep their old
          settings).
          {done.backup ? (
            <>
              {" "}
              Your previous settings are saved in <code>{done.backup}</code>.
            </>
          ) : null}
          {done.removed.length ? ` Removed older entries: ${done.removed.join(", ")}.` : ""}
        </p>
      ) : null}
      {err ? (
        <p className="small" role="alert">
          {err}
        </p>
      ) : null}
    </section>
  );
}
