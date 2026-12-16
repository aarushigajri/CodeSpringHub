// The shell: sign-in with the one-time link, the top bar (brand and tagline, Hub | App, search, details,
// theme, you), the left menu, and the page for the current path.

import { useEffect, useRef, useState } from "react";
import { api, type Hit, type Me } from "./api";
import { About } from "./pages/About";
import { Activity } from "./pages/Activity";
import { Connect } from "./pages/Connect";
import { Data } from "./pages/Data";
import { Home } from "./pages/Home";
import { Knowledge } from "./pages/Knowledge";
import { MySpace } from "./pages/MySpace";
import { Pipelines } from "./pages/Pipelines";
import { RunPage, Runs } from "./pages/Runs";
import { Settings } from "./pages/Settings";
import { Icon, Link, Logo, PrefsContext, TAGLINE, navigate, useAppOpener, useLoad, useLocation } from "./ui";

type Phase = "starting" | "in" | "out";

function readTicket(): string | null {
  const m = /(?:^|[#&])ticket=([A-Za-z0-9_-]{32,64})/.exec(location.hash);
  return m ? m[1] : null;
}

export function App() {
  const [phase, setPhase] = useState<Phase>("starting");
  const [light, setLight] = useState(() => localStorage.getItem("csh-theme") === "light");
  const [details, setDetails] = useState(() => localStorage.getItem("csh-details") === "1");

  useEffect(() => {
    const ticket = readTicket();
    // The ticket leaves the address bar at once, so it isn't kept in history or bookmarks.
    if (location.hash) history.replaceState(null, "", location.pathname + location.search);
    (ticket ? api.session(ticket) : api.sessionState()).then(
      (r) => setPhase(r.data.signed_in ? "in" : "out"),
      () => setPhase("out"),
    );
    const out = () => setPhase("out");
    window.addEventListener("csh-signed-out", out);
    return () => window.removeEventListener("csh-signed-out", out);
  }, []);

  useEffect(() => {
    localStorage.setItem("csh-theme", light ? "light" : "dark");
    document.documentElement.className = light ? "t-light" : "t-dark";
  }, [light]);
  useEffect(() => localStorage.setItem("csh-details", details ? "1" : "0"), [details]);

  if (phase === "starting")
    return (
      <div className="center" role="status">
        <span className="spin" aria-hidden="true" />
        <span className="sr-only">Signing in</span>
      </div>
    );
  if (phase === "out") return <SignedOut />;
  return (
    <PrefsContext.Provider value={{ details }}>
      <Shell light={light} setLight={setLight} details={details} setDetails={setDetails} />
    </PrefsContext.Provider>
  );
}

function SignedOut() {
  return (
    <div className="center">
      <div className="card">
        <div className="brand" style={{ marginBottom: 16 }}>
          <Logo /> CodeSpringHub
        </div>
        <h1>Open the portal from Claude</h1>
        <p className="muted">
          Portal links work once and expire after 15 minutes, so this one can't be used again. Ask Claude
          <em> "open my CodeSpringHub portal"</em> for a fresh link.
        </p>
      </div>
    </div>
  );
}

const HUB_MENU = [
  { to: "/", label: "Home", icon: "home" },
  { to: "/my-space", label: "My space", icon: "space" },
  { to: "/data", label: "Data", icon: "data" },
  { to: "/runs", label: "Runs", icon: "runs" },
  { to: "/pipelines", label: "Pipelines", icon: "pipes" },
  { to: "/knowledge", label: "Knowledge", icon: "book" },
  { to: "/activity", label: "Activity", icon: "clock" },
] as const;

// Kept at the foot of the menu: set-up and the about page.
const FOOT_MENU = [
  { to: "/connect", label: "Connect", icon: "plug" },
  { to: "/settings", label: "Settings", icon: "gear" },
  { to: "/about", label: "About Hub", icon: "info" },
] as const;

function Shell(props: { light: boolean; setLight: (v: boolean) => void; details: boolean; setDetails: (v: boolean) => void }) {
  const { path, params } = useLocation();
  const me = useLoad(api.me);
  const app = useAppOpener();
  const searchBox = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchBox.current?.focus();
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);

  const counts = me.data?.counts;
  const countFor: Record<string, number | undefined> = { "/data": counts?.datasets, "/runs": counts?.runs, "/my-space": counts?.documents };
  const active = (to: string) => (to === "/" ? path === to : path === to || path.startsWith(to + "/"));

  let page;
  if (path === "/") page = <Home me={me.data} reloadMe={me.reload} />;
  else if (path === "/my-space") page = <MySpace />;
  else if (path === "/data") page = <Data />;
  else if (path === "/runs") page = <Runs />;
  else if (path.startsWith("/runs/")) page = <RunPage runId={decodeURIComponent(path.slice(6))} view={params.get("view") ?? "progress"} />;
  else if (path === "/pipelines") page = <Pipelines />;
  else if (path === "/knowledge") page = <Knowledge initial={params.get("id")} />;
  else if (path === "/activity") page = <Activity />;
  else if (path === "/settings") page = <Settings me={me.data} />;
  else if (path === "/connect") page = <Connect reloadMe={me.reload} />;
  else if (path === "/about") page = <About me={me.data} />;
  else page = <NotFoundPage />;

  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="topbar">
        <Link to="/" className="brand">
          <Logo /> CodeSpring
        </Link>
        <p className="tagline" style={{ margin: 0 }}>
          {TAGLINE[0]} <em>{TAGLINE[1]}</em>
        </p>
        <nav className="switch" aria-label="Workspace">
          <Link to="/" current>
            Hub
          </Link>
          <a
            href="#"
            onClick={(e) => {
              e.preventDefault();
              void app.open();
            }}
            title="Opens CodeSpringApp in its own tab"
          >
            App
          </a>
        </nav>
        <SearchBox inputRef={searchBox} />
        <div className="top-right">
          <button className="toggle" aria-pressed={props.details} onClick={() => props.setDetails(!props.details)}>
            <span className="track" aria-hidden="true" />
            <span className="label">Show details</span>
          </button>
          <button
            className="icon-btn"
            onClick={() => props.setLight(!props.light)}
            aria-label={props.light ? "Switch to dark mode" : "Switch to light mode"}
            title={props.light ? "Dark mode" : "Light mode"}
          >
            <Icon name={props.light ? "sun" : "moon"} />
          </button>
          <span className="avatar" title={`Signed in as ${me.data?.user ?? ""}`} aria-label={`Signed in as ${me.data?.user ?? ""}`}>
            {(me.data?.user ?? "?").slice(0, 2).toUpperCase()}
          </span>
        </div>
      </header>
      <div className="layout">
        <nav className="rail" aria-label="Hub">
          {HUB_MENU.map((m) => (
            <Link key={m.to} to={m.to} current={active(m.to)}>
              <Icon name={m.icon} />
              {m.label}
              {countFor[m.to] !== undefined ? <span className="count">{countFor[m.to]}</span> : null}
            </Link>
          ))}
          <span className="rail-gap" aria-hidden="true" />
          {FOOT_MENU.map((m) => (
            <Link key={m.to} to={m.to} current={active(m.to)}>
              <Icon name={m.icon} />
              {m.label}
              {m.to === "/connect" && me.data ? (
                <span
                  className={`status-dot ${me.data.claude === "connected" ? "ok" : ""}`}
                  role="img"
                  aria-label={me.data.claude === "connected" ? "Claude is connected" : "Claude isn't connected yet"}
                  title={me.data.claude === "connected" ? "Claude is connected" : "Claude isn't connected yet"}
                />
              ) : null}
            </Link>
          ))}
        </nav>
        <main id="main" tabIndex={-1}>
          {page}
        </main>
      </div>
      {app.dialog}
    </div>
  );
}

function NotFoundPage() {
  return (
    <div className="empty">
      That page isn't here. <Link to="/">Go to Home</Link>
    </div>
  );
}

function SearchBox({ inputRef }: { inputRef: React.RefObject<HTMLInputElement | null> }) {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<{ kb: Hit[]; mine: Hit[] } | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const qy = query.trim();
    if (qy.length < 2) {
      setHits(null);
      return;
    }
    const t = setTimeout(() => {
      setBusy(true);
      Promise.allSettled([api.kbSearch(qy), api.mySearch(qy)]).then(([kb, mine]) => {
        setHits({
          kb: kb.status === "fulfilled" ? kb.value.data.results : [],
          mine: mine.status === "fulfilled" ? mine.value.data.results : [],
        });
        setBusy(false);
      });
    }, 250);
    return () => clearTimeout(t);
  }, [query]);

  useEffect(() => {
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, []);

  const go = (to: string) => {
    setOpen(false);
    setQuery("");
    navigate(to);
  };

  return (
    <div className="search-btn" ref={box} role="search">
      <Icon name="search" />
      <label htmlFor="hub-search" className="sr-only">
        Search
      </label>
      <input
        id="hub-search"
        ref={inputRef}
        placeholder="Search guidance and your documents"
        value={query}
        autoComplete="off"
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            setOpen(false);
            (e.target as HTMLInputElement).blur();
          }
        }}
      />
      <span className="kbd mono" aria-hidden="true">
        Ctrl K
      </span>
      {open && query.trim().length >= 2 ? (
        <div className="search-panel" aria-live="polite">
          {busy ? <p className="muted small">Searching…</p> : null}
          {hits && !hits.kb.length && !hits.mine.length ? <p className="muted">No matches.</p> : null}
          {hits?.mine.length ? <HitList title="Your documents" hits={hits.mine} onPick={(h) => go(`/my-space?doc=${encodeURIComponent(h.id)}`)} /> : null}
          {hits?.kb.length ? <HitList title="Knowledge" hits={hits.kb} onPick={(h) => go(`/knowledge?id=${encodeURIComponent(h.id)}`)} /> : null}
        </div>
      ) : null}
    </div>
  );
}

function HitList({ title, hits, onPick }: { title: string; hits: Hit[]; onPick: (h: Hit) => void }) {
  return (
    <section>
      <h3 className="muted small" style={{ padding: "8px 10px 0" }}>
        {title}
      </h3>
      <ul className="list">
        {hits.map((h) => (
          <li key={h.id + (h.section ?? "")}>
            <button className="row-btn" onClick={() => onPick(h)}>
              <span style={{ minWidth: 0 }}>
                <strong>{h.title}</strong>
                {h.section ? <span className="muted"> · {h.section}</span> : null}
                {h.snippet ? <div className="small muted">{h.snippet}</div> : null}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export type { Me };
