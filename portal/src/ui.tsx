// Small shared pieces: routing, data loading, markdown, status labels.

import DOMPurify from "dompurify";
import { marked } from "marked";
import { type ReactNode, type MouseEvent, useCallback, useEffect, useRef, useState, useSyncExternalStore, createContext, useContext } from "react";
import { ApiError, api as _api, type Reply } from "./api";

// ---- routing (history API; the server answers every page path with index.html) -----------------

const listeners = new Set<() => void>();
window.addEventListener("popstate", () => listeners.forEach((l) => l()));

export function navigate(to: string) {
  if (to === location.pathname + location.search) return;
  history.pushState(null, "", to);
  listeners.forEach((l) => l());
  window.scrollTo(0, 0);
}

export function useLocation(): { path: string; params: URLSearchParams } {
  const href = useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => location.pathname + location.search,
  );
  const url = new URL(href, location.origin);
  return { path: url.pathname, params: url.searchParams };
}

export function Link(props: { to: string; children: ReactNode; className?: string; current?: boolean; title?: string }) {
  const click = (e: MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    navigate(props.to);
  };
  return (
    <a href={props.to} onClick={click} className={props.className} title={props.title} aria-current={props.current ? "page" : undefined}>
      {props.children}
    </a>
  );
}

export const TAGLINE = ["Science makes life better.", "We make science easier."] as const;

// ---- settings shared by every page --------------------------------------------------------------

export type Prefs = { details: boolean };
export const PrefsContext = createContext<Prefs>({ details: false });
export const usePrefs = () => useContext(PrefsContext);

// ---- loading ------------------------------------------------------------------------------------

export type Loaded<T> = { data?: T; reply?: Reply<T>; error?: ApiError; loading: boolean; reload: () => void };

export function useLoad<T>(load: () => Promise<Reply<T>>, deps: unknown[] = []): Loaded<T> {
  const [state, setState] = useState<{ reply?: Reply<T>; error?: ApiError; loading: boolean }>({ loading: true });
  const [tick, setTick] = useState(0);
  const run = useCallback(load, deps);
  useEffect(() => {
    let live = true;
    setState((s) => ({ ...s, loading: true }));
    run().then(
      (reply) => live && setState({ reply, loading: false }),
      (error: unknown) =>
        live &&
        setState({
          error: error instanceof ApiError ? error : new ApiError(0, { code: "BACKEND_ERROR", message: String(error) }),
          loading: false,
        }),
    );
    return () => {
      live = false;
    };
  }, [run, tick]);
  return { data: state.reply?.data, reply: state.reply, error: state.error, loading: state.loading, reload: () => setTick((t) => t + 1) };
}

export function Status<T>(props: { of: Loaded<T>; empty?: boolean; emptyText?: string }) {
  const { of } = props;
  if (of.loading && !of.data)
    return (
      <p className="muted" role="status">
        <span className="spin" aria-hidden="true" /> Loading…
      </p>
    );
  if (of.error) return <ErrorNote error={of.error} />;
  if (props.empty) return <div className="empty">{props.emptyText ?? "Nothing here yet."}</div>;
  return null;
}

export function ErrorNote({ error }: { error: ApiError | { message: string; fix?: string } }) {
  const e = error instanceof ApiError ? error.error : error;
  return (
    <div className="notice bad" role="alert">
      <strong>{e.message}</strong>
      {e.fix ? <div className="small muted">{e.fix}</div> : null}
    </div>
  );
}

export function Warnings({ list }: { list?: string[] }) {
  if (!list?.length) return null;
  return (
    <div className="notice warn" role="status">
      {list.map((w) => (
        <div key={w}>{w}</div>
      ))}
    </div>
  );
}

// ---- markdown (knowledge pages and documents; always sanitised) --------------------------------

marked.setOptions({ gfm: true, breaks: false });

export function Markdown({ text }: { text: string }) {
  const html = DOMPurify.sanitize(marked.parse(text, { async: false }) as string, {
    FORBID_TAGS: ["style", "form", "input", "button", "iframe"],
    FORBID_ATTR: ["style"],
  });
  return <div className="prose" dangerouslySetInnerHTML={{ __html: html }} />;
}

// Links in sanitised markdown open in a new tab and send no referrer.
DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A") {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
});

// ---- run states ---------------------------------------------------------------------------------

export function stateTone(state: string): "ok" | "warn" | "bad" | "" {
  if (state === "finished" || state === "complete" || state === "skipped") return "ok";
  if (state === "failed") return "bad";
  if (state === "paused" || state === "stopped" || state === "cancelled") return "warn";
  return "";
}

export function StateChip({ state }: { state: string }) {
  const tone = stateTone(state);
  return (
    <span className={`chip ${tone}`}>
      <span className={`dot ${tone || (state === "running" ? "ok" : "")}`} aria-hidden="true" />
      {state}
    </span>
  );
}

export function when(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function Icon({ name }: { name: "home" | "space" | "data" | "runs" | "pipes" | "book" | "gear" | "plug" | "doc" | "clock" | "sun" | "moon" | "search" | "results" | "play" | "info" }) {
  const paths: Record<string, ReactNode> = {
    home: <path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z" />,
    space: (
      <>
        <circle cx="12" cy="8" r="4" />
        <path d="M4 21c0-4 4-6 8-6s8 2 8 6" />
      </>
    ),
    data: (
      <>
        <ellipse cx="12" cy="5" rx="8" ry="3" />
        <path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" />
      </>
    ),
    runs: <path d="M4 6h16M4 12h10M4 18h6M17 15l4 3-4 3z" />,
    pipes: <path d="M4 7h6v4h4V7h6M4 17h16M10 11v6" />,
    book: <path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2zM4 21V5" />,
    gear: (
      <>
        <circle cx="12" cy="12" r="3" />
        <path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1" />
      </>
    ),
    plug: <path d="M9 2v6M15 2v6M6 8h12v3a6 6 0 0 1-12 0zM12 17v5" />,
    doc: <path d="M6 2h9l5 5v15H6zM14 2v6h6" />,
    clock: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    sun: (
      <>
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5" />
      </>
    ),
    moon: <path d="M20 14A8 8 0 1 1 10 4a7 7 0 0 0 10 10z" />,
    search: (
      <>
        <circle cx="11" cy="11" r="7" />
        <path d="M20 20l-4-4" />
      </>
    ),
    results: <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />,
    play: <path d="M7 4l13 8-13 8z" />,
    info: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 11v5M12 8h.01" />
      </>
    ),
  };
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {paths[name]}
    </svg>
  );
}

export function Logo() {
  return (
    <span className="logo" aria-hidden="true">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--ac-tx)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12 21V11" />
        <path d="M12 11c0-4 3-7 7-7 0 4-3 7-7 7z" />
        <path d="M12 14c0-3-2.5-5.5-6-5.5 0 3 2.5 5.5 6 5.5z" />
      </svg>
    </span>
  );
}

// ---- CodeSpringApp: one click opens it (the Hub starts it if needed) --------------------------

export function useAppOpener() {
  const [dialog, setDialog] = useState<{ command: string; launcher: string; warning?: string } | null>(null);
  const open = async (runId?: string) => {
    // Open the tab inside the click itself, or the browser blocks it as a pop-up; the App can take a
    // minute to start, so the tab says so until its link arrives.
    const tab = window.open("", "_blank");
    if (tab) {
      tab.opener = null;
      tab.document.title = "Opening CodeSpringApp";
      tab.document.body.style.cssText = "font-family:system-ui,sans-serif;background:#0b1222;color:#e8edf7;padding:3rem";
      tab.document.body.textContent = "Opening CodeSpringApp… (the first time it can take up to a minute)";
    }
    try {
      const r = await _api.app(runId);
      if (tab) tab.location.href = r.data.link;
      else window.open(r.data.link, "_blank", "noopener");
      if (r.warnings?.length) setDialog({ command: r.data.command, launcher: r.data.launcher, warning: r.warnings[0] });
    } catch (e) {
      tab?.close();
      setDialog({ command: "codespring app", launcher: "https://github.com/jamesrouse1/CodeSpringLauncher", warning: e instanceof ApiError ? e.error.message : String(e) });
    }
  };
  const node = dialog ? <AppDialog {...dialog} onClose={() => setDialog(null)} /> : null;
  return { open, dialog: node };
}

function AppDialog(props: { command: string; launcher: string; warning?: string; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => ref.current?.showModal(), []);
  const copied = useCopy();
  return (
    <dialog ref={ref} className="modal" onClose={props.onClose} aria-labelledby="app-dialog-title">
      <h2 id="app-dialog-title">Open CodeSpringApp</h2>
      {props.warning ? <p className="muted">{props.warning}</p> : null}
      <p style={{ margin: 0 }}>If it didn't open, open it with the CodeSpring launcher. In your laptop's terminal, run:</p>
      <div className="cmd">
        <code>{props.command}</code>
        <button className="btn small" onClick={() => copied.copy(props.command)}>
          {copied.done ? "Copied" : "Copy"}
        </button>
      </div>
      <p className="small muted">
        <code>codespring both</code> opens CodeSpringApp and this portal. First time?{" "}
        <a href={props.launcher} target="_blank" rel="noopener noreferrer">
          Set up the launcher
        </a>
        .
      </p>
      <div className="actions">
        <button className="btn primary" onClick={() => ref.current?.close()}>
          Done
        </button>
      </div>
    </dialog>
  );
}

export function useCopy() {
  const [done, setDone] = useState(false);
  const copy = (text: string) =>
    navigator.clipboard?.writeText(text).then(
      () => {
        setDone(true);
        setTimeout(() => setDone(false), 2000);
      },
      () => setDone(false),
    );
  return { copy, done };
}

/** Claude Desktop's link for a new chat with `prompt` typed in (not sent). */
export function claudeLink(prompt: string) {
  return "claude://claude.ai/new?q=" + encodeURIComponent(prompt);
}

/**
 * Opens Claude Desktop with a ready question typed in; the person reads it and sends it.
 * The question is copied too, so it can be pasted if Claude Desktop isn't installed.
 * Prompts name Hub IDs only, never file paths.
 */
export function OpenInClaude({ prompt, label = "Ask Claude", primary = false, small = false }: { prompt: string; label?: string; primary?: boolean; small?: boolean }) {
  const [shown, setShown] = useState(false);
  const open = () => {
    void navigator.clipboard?.writeText(prompt).catch(() => undefined);
    setShown(true);
    setTimeout(() => setShown(false), 4000);
  };
  return (
    <>
      <a className={["btn", primary ? "primary" : "", small ? "small" : ""].filter(Boolean).join(" ")} href={claudeLink(prompt)} onClick={open} title={`Opens Claude Desktop with: "${prompt}"`}>
        {label}
      </a>
      {shown ? (
        <div className="toast" role="status">
          Opening Claude with this question; send it there. It's copied too, if Claude doesn't open.
        </div>
      ) : null}
    </>
  );
}
