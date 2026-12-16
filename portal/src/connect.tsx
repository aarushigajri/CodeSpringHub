// Connect Claude: is this person's Claude using the Hub? The short summary shown on Home and in
// Settings; the full steps live on the Connect page (pages/Connect.tsx).

import type { Claude } from "./api";
import { Link, useCopy } from "./ui";

export const TRY_PROMPT = "Check my CodeSpring setup.";

export function Copyable({ text, block, label }: { text: string; block?: boolean; label?: string }) {
  const c = useCopy();
  return (
    <div className="cmd" style={block ? { alignItems: "flex-start" } : undefined}>
      {block ? (
        <pre className="small" style={{ margin: 0, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {text}
        </pre>
      ) : (
        <code style={{ overflowWrap: "anywhere" }}>{text}</code>
      )}
      <button className="btn small" onClick={() => c.copy(text)} aria-label={label ? `Copy ${label}` : "Copy"}>
        {c.done ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

export function claudeHeadline(c: Claude): { tone: "ok" | "warn"; text: string } {
  if (c.state === "connected") return { tone: "ok", text: c.last_used_ago ? `Connected · Claude last used the Hub ${c.last_used_ago}` : "Connected" };
  if (c.state === "waiting")
    return { tone: "warn", text: `Set up on your ${c.laptop === "windows" ? "Windows laptop" : "Mac"}${c.set_up_ago ? ` ${c.set_up_ago}` : ""} · waiting for Claude` };
  return { tone: "warn", text: "Not connected yet" };
}

/** One line of status and what to do next, with a link to the Connect page. */
export function ConnectClaude({ claude: c }: { claude: Claude }) {
  const head = claudeHeadline(c);
  const next =
    c.state === "connected"
      ? "New laptop? The Connect page has the one command to run on it."
      : c.state === "waiting"
        ? `Quit and reopen Claude Desktop, then ask it: "${TRY_PROMPT}"`
        : `Run ${c.launcher_command} on your laptop. It takes a minute.`;
  return (
    <div style={{ display: "grid", gap: 6 }}>
      <div className="status-line">
        <span className={`dot ${head.tone}`} aria-hidden="true" />
        <span style={{ fontWeight: 600 }}>{head.text}</span>
      </div>
      <p className="small muted" style={{ margin: 0 }}>
        {next} <Link to="/connect">{c.state === "connected" ? "Connect page" : "How to connect"}</Link>
      </p>
    </div>
  );
}
