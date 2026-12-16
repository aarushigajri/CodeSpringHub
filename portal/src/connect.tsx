// Connect Claude: is this person's Claude using the Hub, and how to connect it (`codespring claude`).
// Shown in Settings and in the Home map's Connection panel.

import type { Claude } from "./api";
import { useCopy } from "./ui";

const TRY_PROMPT = "Check my CodeSpring setup.";

function Copyable({ text, block }: { text: string; block?: boolean }) {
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
      <button className="btn small" onClick={() => c.copy(text)}>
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

export function ConnectClaude({ claude: c }: { claude: Claude }) {
  const head = claudeHeadline(c);
  const tryIt = useCopy();
  return (
    <div style={{ display: "grid", gap: 10 }}>
      <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
        <span className={`dot ${head.tone}`} aria-hidden="true" />
        <strong>{head.text}</strong>
      </div>

      {c.state === "waiting" ? (
        <p style={{ margin: 0 }}>
          Quit and reopen Claude Desktop, then ask it: <em>"{TRY_PROMPT}"</em>{" "}
          <button className="btn small" onClick={() => tryIt.copy(TRY_PROMPT)}>
            {tryIt.done ? "Copied" : "Copy"}
          </button>
          . This page shows Connected once Claude has used the Hub.
        </p>
      ) : null}

      {c.state !== "connected" ? (
        <>
          <p style={{ margin: 0 }}>
            {c.state === "waiting" ? "Didn't work? Run it again. " : ""}On your laptop (CSHL network or VPN), in Terminal on a Mac or Git Bash on
            Windows, run:
          </p>
          <Copyable text={c.launcher_command} />
          <p className="small muted" style={{ margin: 0 }}>
            It sets up SSH sign-in without a password (once), adds <strong>{c.connector}</strong> to Claude Desktop, and opens this page again. No
            launcher yet?{" "}
            <a href="https://github.com/jamesrouse1/CodeSpringLauncher" target="_blank" rel="noopener noreferrer">
              Install it first
            </a>
            .
          </p>
        </>
      ) : (
        <p className="small muted" style={{ margin: 0 }}>
          New laptop? Run <code>{c.launcher_command}</code> on it.
        </p>
      )}

      <details>
        <summary className="small">Without the launcher, or for Claude Code</summary>
        <div style={{ display: "grid", gap: 6, marginTop: 8 }}>
          <p className="small muted" style={{ margin: 0 }}>
            These need SSH sign-in to <code>{c.host}</code> without a password (an SSH key) already working.
          </p>
          <p className="small" style={{ margin: "6px 0 0" }}>
            Claude Desktop: add this to Settings, Developer, Edit Config (<code>claude_desktop_config.json</code>), then restart it.
          </p>
          <Copyable text={c.desktop_json} block />
          <p className="small" style={{ margin: "6px 0 0" }}>Claude Code on your laptop:</p>
          <Copyable text={c.claude_code_laptop} />
          <p className="small" style={{ margin: "6px 0 0" }}>Claude Code on the cluster:</p>
          <Copyable text={c.claude_code_cluster} />
          <p className="small" style={{ margin: "6px 0 0" }}>
            Optional: so Claude reaches for the Hub first, add this to your personal preferences in Claude:
          </p>
          <Copyable text={c.preference} block />
        </div>
      </details>

      <p className="small muted" style={{ margin: 0 }}>
        {c.notice} The web version of Claude (claude.ai in a browser) can't connect yet.
      </p>
    </div>
  );
}
