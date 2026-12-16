// About Hub: what CodeSpring is and why, from the approved front-page mockup.

import { useRef, useState } from "react";
import type { Me } from "../api";
import { Link, TAGLINE } from "../ui";

function Tick() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M5 12l5 5 9-10" />
    </svg>
  );
}

export function About({ me }: { me?: Me }) {
  const [open, setOpen] = useState(true);
  const how = useRef<HTMLElement>(null);
  const connected = me?.claude === "connected";

  return (
    <div className="about">
      <section className="band dots" aria-labelledby="about-title">
        <div className="wrap hero">
          <div>
            <span className="badge">CSHL · Bioinformatics Shared Resource</span>
            <h1 className="big" id="about-title">
              <span>{TAGLINE[0]}</span>
              <span>{TAGLINE[1]}</span>
            </h1>
            <p className="sub">AI that knows how CSHL does science.</p>
            <p className="intro">
              CodeSpring connects Claude to trusted CSHL knowledge, your own documents and BSR-tested pipelines. Answers show their sources.
              Analyses run on CSHL systems.
            </p>
            <div className="actions" style={{ marginTop: 32 }}>
              {connected ? (
                <Link to="/" className="btn primary">
                  Open your hub
                </Link>
              ) : (
                <Link to="/connect" className="btn primary">
                  Connect Claude
                </Link>
              )}
              <button className="btn" onClick={() => how.current?.scrollIntoView({ behavior: "smooth", block: "start" })}>
                How it works
              </button>
            </div>
          </div>

          <div className="example" aria-label="Example of an answer with sources">
            <div className="example-head">
              <span>Claude · connected to CodeSpring</span>
              <span>example</span>
            </div>
            <div className="example-body">
              <div className="bubble">Which reference genome should I use for my mouse ATAC-seq run?</div>
              <div>
                <div className="mono small muted" style={{ marginBottom: 8 }}>
                  Searched the library · 3 pages
                </div>
                <span className="src">[1] BSR · Reference genomes</span>
                <span className="src">[2] BSR · ATAC-seq guide</span>
                <span className="src mine">[3] Your notes · ATAC time course</span>
              </div>
              <p>
                Use BSR's standard mouse reference <span className="cite">[1][2]</span>. Your notes say the samples were sequenced paired-end, so
                the ATAC-seq pipeline runs in paired-end mode <span className="cite">[3]</span>.
              </p>
            </div>
          </div>
        </div>
      </section>

      <section className="band" aria-labelledby="why-title">
        <div className="wrap">
          <h2 className="section" id="why-title">
            General AI doesn't know your lab. CodeSpring gives it context, with guardrails.
          </h2>
          <div className="why">
            <div>
              <div>
                <span className="eyebrow" style={{ margin: 0 }}>
                  SAFER
                </span>
                <h3>Answers you can check</h3>
              </div>
              <ul className="ticks">
                <li>
                  <Tick />
                  Answers name their sources
                </li>
                <li>
                  <Tick />
                  Your data files stay on CSHL systems
                </li>
                <li>
                  <Tick />
                  Only BSR-tested pipelines
                </li>
                <li>
                  <Tick />
                  Nothing runs until you say go
                </li>
              </ul>
            </div>
            <div>
              <div>
                <span className="eyebrow" style={{ margin: 0 }}>
                  SIMPLER
                </span>
                <h3>Plain words in</h3>
              </div>
              <div className="before-now">
                <span className="mono small muted">BEFORE</span>
                <span className="mono small muted" style={{ textDecoration: "line-through" }}>
                  ssh, sbatch, file paths, scripts
                </span>
                <span className="mono small" style={{ color: "var(--ac)" }}>
                  NOW
                </span>
                <span>"Run bulk RNA-seq on my new samples."</span>
              </div>
            </div>
            <div>
              <div>
                <span className="eyebrow" style={{ margin: 0 }}>
                  MORE STREAMLINED
                </span>
                <h3>Question to report, one conversation</h3>
              </div>
              <div className="flowline">
                <span>Question</span>
                <i aria-hidden="true" />
                <span>Method</span>
                <i aria-hidden="true" />
                <span>Data check</span>
                <i aria-hidden="true" />
                <span>Run</span>
                <i aria-hidden="true" />
                <span>Report</span>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="band dots" aria-labelledby="how-title" ref={how}>
        <div className="wrap">
          <div className="frame-head" style={{ alignItems: "flex-end", marginBottom: 0 }}>
            <div style={{ maxWidth: 640 }}>
              <h2 className="section" id="how-title">
                An open-book exam, not a closed-book one
              </h2>
              <p className="muted" style={{ margin: "12px 0 0" }}>
                Switch between the two to see the difference.
              </p>
            </div>
            <div className="compare" role="group" aria-label="Compare">
              <button aria-pressed={!open} onClick={() => setOpen(false)}>
                AI on its own
              </button>
              <button className="open" aria-pressed={open} onClick={() => setOpen(true)}>
                With CodeSpring
              </button>
            </div>
          </div>
          <div className="diagram" aria-live="polite">
            {open ? (
              <>
                <div className="diagram-row">
                  <span className="pill">Your question</span>
                  <i aria-hidden="true" />
                  <div className="library">
                    <small>THE LIBRARY</small>
                    <span>BSR guides</span>
                    <span>Core protocols</span>
                    <span>Public data</span>
                    <span>Your documents</span>
                  </div>
                  <i aria-hidden="true" />
                  <span className="pill">Claude reads the right pages</span>
                  <i aria-hidden="true" />
                  <span className="pill answer">Answer + sources</span>
                </div>
                <p>
                  Before answering, Claude looks up the relevant pages, answers from them, and tells you which ones it used. Specialists call this{" "}
                  <em>retrieval-augmented generation</em>, or RAG.
                </p>
              </>
            ) : (
              <>
                <div className="diagram-row closed">
                  <span className="pill">Your question</span>
                  <i aria-hidden="true" />
                  <span className="memory">Memory only</span>
                  <i aria-hidden="true" />
                  <span className="pill unsure">Answer, no sources</span>
                </div>
                <p>
                  Like a student in a closed-book exam: usually right, sometimes confidently wrong, and it has never seen CSHL's protocols or your
                  notes.
                </p>
              </>
            )}
          </div>
        </div>
      </section>

      <section className="band" aria-labelledby="better-title">
        <div className="wrap better">
          <div>
            <h2 className="section" id="better-title">
              The library gets better with you
            </h2>
            <p className="muted" style={{ margin: "16px 0 0", maxWidth: 420 }}>
              Claude is only as good as the pages it can read. Each thing you add gives it better pages to work from.
            </p>
            <div className="actions">
              <Link to="/my-space" className="btn">
                Open My space
              </Link>
            </div>
          </div>
          <div className="table">
            <div>
              <span>YOU ADD</span>
              <span />
              <span>CLAUDE CAN NOW</span>
            </div>
            <div>
              <b>A protocol you use</b>
              <span className="arrow" aria-hidden="true">
                →
              </span>
              <span>Follow your steps and cite them</span>
            </div>
            <div>
              <b>A one-line description of a dataset</b>
              <span className="arrow" aria-hidden="true">
                →
              </span>
              <span>Find it and explain it</span>
            </div>
            <div>
              <b>A correction you save</b>
              <span className="arrow" aria-hidden="true">
                →
              </span>
              <span>Avoid the same mistake next time</span>
            </div>
          </div>
        </div>
      </section>

      <section className="band" aria-labelledby="inside-title">
        <div className="wrap">
          <h2 className="section" id="inside-title">
            What's in the Hub
          </h2>
          <div className="facts">
            <div>
              <h3>Knowledge</h3>
              <p>BSR's guidance and the CSHL core facilities' shared pages, written by their own staff.</p>
            </div>
            <div>
              <h3>My space</h3>
              <p>Your context page and documents. Only you, and Claude working for you, can read them.</p>
            </div>
            <div>
              <h3>Data</h3>
              <p>Pointers to your folders on the cluster, with a short description. CodeSpring never copies your data.</p>
            </div>
            <div>
              <h3>Pipelines and runs</h3>
              <p>BSR's tested pipelines, run under your own cluster account after you confirm. Results land in your own folder.</p>
            </div>
            <div>
              <h3>CodeSpringApp</h3>
              <p>BSR's pipeline app, to follow a run step by step and open its results.</p>
            </div>
            <div>
              <h3>Privacy</h3>
              <p>BSR sees which Hub tools were used and when, never your chats, questions, documents or results.</p>
            </div>
          </div>
        </div>
      </section>

      <footer>
        <div className="wrap end">
          <div>
            <strong>Run by CSHL's Bioinformatics Shared Resource.</strong>
            <span className="muted small">
              Questions or ideas? Ask Claude <em>"How do I reach BSR?"</em>
              {me?.version ? ` · CodeSpringHub ${me.version}` : ""}
            </span>
          </div>
          {connected ? null : (
            <Link to="/connect" className="btn primary">
              Connect Claude
            </Link>
          )}
        </div>
      </footer>
    </div>
  );
}
