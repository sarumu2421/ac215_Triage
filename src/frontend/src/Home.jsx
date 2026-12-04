import { useEffect, useRef, useState } from "react";

// homepage: what triage does + a way into each step. full-height "scenes"; while scrolling, the page
// background and the glow behind it blend from one scene's color to the next and each scene's
// content fades/drifts in and out, so one section melts into the next. colors: white w a faint grey glow,
// then a soft blue / pink / green tint per step, then the accent. rgb triplets so they can be
// blended (see useSceneBlend); each step's deeper shade (--scene-ink) is in styles.css
const SCENES = [
  { id: "intro", label: "Overview", bg: [255, 255, 255], glow: [234, 236, 240] },
  { id: "profile", label: "Patient Profile", bg: [234, 241, 251], glow: [184, 207, 240] },
  { id: "trials", label: "Candidate Trials", bg: [251, 237, 243], glow: [241, 191, 213] },
  { id: "review", label: "Review Queue", bg: [232, 244, 236], glow: [185, 220, 196] },
  { id: "start", label: "Get started", bg: [34, 34, 34], glow: [72, 72, 70] },
];

// onNavigate(tab name) - opens one of the app's pages (App.jsx TABS)
export default function Home({ onNavigate }) {
  const root = useRef(null);
  const active = useSceneBlend(root);
  const scrollTo = (id) => {
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const behavior = reduce ? "auto" : "smooth";
    // the intro: back to the very top (top bar included). the others: centred in the window
    if (id === "intro") window.scrollTo({ top: 0, behavior });
    else document.getElementById(`scene-${id}`)?.scrollIntoView?.({ behavior, block: "center" });
  };

  return (
    <div className="home" ref={root}>
      <div className="home-glow" aria-hidden="true" />

      <nav className="scene-rail" aria-label="Homepage sections">
        {SCENES.map((s, i) => (
          <button key={s.id} type="button" className={`rail-dot${i === active ? " active" : ""}`}
            aria-label={`${s.label} section`} aria-current={i === active ? "true" : undefined} onClick={() => scrollTo(s.id)} />
        ))}
      </nav>

      <section className="scene" id="scene-intro">
        <div className="scene-inner hero">
          <div>
            <p className="eyebrow">Clinical trial matching for breast cancer</p>
            <h1 className="display">Find the right trial for every patient.</h1>
            <p className="lede">
              Triage matches a breast cancer patient's profile against recruiting trials from
              ClinicalTrials.gov. You get the 10 best-matching trials, ranked. The top 3 are checked
              against every eligibility criterion, with an explanation of why each criterion 
              is met or not.
            </p>
            <div className="hero-buttons">
              <button className="primary" onClick={() => onNavigate("Patient Profile")}>Start with a patient →</button>
              <button className="secondary" onClick={() => scrollTo("profile")}>See how it works</button>
            </div>
          </div>
          <Funnel />
        </div>
        <svg className="scroll-cue" viewBox="0 0 16 44" width="16" height="44" aria-hidden="true" fill="none"
          stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
          <path d="M8 1v40M2 35l6 6 6-6" />
        </svg>
      </section>

      <Scene id="profile" step={1} title="Describe the patient"
        button="Open Patient Profile" onClick={() => onNavigate("Patient Profile")}
        text="Enter the patient's diagnosis, receptor status, stage, treatment history and labs, or load a saved or synthetic patient to start from."
        points={["Required fields are flagged before anything is sent", "Save patients to come back to them later"]}>
        <ProfileMock />
      </Scene>

      <Scene id="trials" step={2} title="See the best candidate trials"
        button="Open Candidate Trials" onClick={() => onNavigate("Candidate Trials")}
        text="The patient is matched against eligibility criteria from ClinicalTrials.gov. The 10 best-matching trials come back ranked, and the top 3 go through a final check against every inclusion and exclusion criterion."
        points={["Each criterion of the top 3 marked met, not met or unknown, with the reason", "The best match highlighted, with the reasoning behind it", "Trials #4–10 listed with links to ClinicalTrials.gov"]}>
        <TrialsMock />
      </Scene>

      <Scene id="review" step={3} title="Resolve what the record can't answer"
        button="Open Review Queue" onClick={() => onNavigate("Review Queue")}
        text="When the patient record doesn't say whether a criterion is met, it goes to the review queue. The coordinator answers it and the trial's status updates everywhere."
        points={["Every unknown criterion grouped by trial", "Trials move to Confirmed, Not a match, or stay in Needs review"]}>
        <ReviewMock />
      </Scene>

      <section className="scene dark" id="scene-start">
        <div className="scene-inner closing">
          <h2 className="display">Ready to match a patient?</h2>
          <p className="lede">Three steps, from patient profile to a reviewed shortlist.</p>
          <div className="step-links">
            {[
              ["Patient Profile", "Describe the patient"],
              ["Candidate Trials", "Top 10, top 3 explained"],
              ["Review Queue", "Answer the unknowns"],
            ].map(([tab, blurb], i) => (
              <button key={tab} type="button" className="step-link" onClick={() => onNavigate(tab)}>
                <span className="step-num" aria-hidden="true">{i + 1}</span>
                <span className="step-link-text">
                  <span className="step-link-title">{tab}</span>
                  <span className="step-link-blurb">{blurb}</span>
                </span>
                <span className="step-link-arrow" aria-hidden="true">→</span>
              </button>
            ))}
          </div>
          <p className="home-foot">
            Trial data from ClinicalTrials.gov. Triage supports coordinators and doesn't replace them:
            confirm eligibility with the trial team before enrolling.
          </p>
        </div>
      </section>
    </div>
  );
}

// one step of the flow: text + a button to the page on one side, a small preview of it on the other
function Scene({ id, step, title, text, points, button, onClick, children }) {
  return (
    <section className="scene" id={`scene-${id}`}>
      <div className={`scene-inner split${step % 2 === 0 ? " flip" : ""}`}>
        <div className="scene-text">
          <p className="eyebrow"><span className="step-num" aria-hidden="true">{step}</span>Step {step}</p>
          <h2 className="display">{title}</h2>
          <p className="lede">{text}</p>
          <ul className="scene-points">
            {points.map((p) => <li key={p}>{p}</li>)}
          </ul>
          <button className="primary" onClick={onClick}>{button} →</button>
        </div>
        <div className="scene-visual" aria-hidden="true">{children}</div>
      </div>
    </section>
  );
}

// hero visual: how the shortlist narrows, from all recruiting trials to one best match
function Funnel() {
  const rows = [
    ["Recruiting trials", "ClinicalTrials.gov"],
    ["10 ranked candidates", "best matches for the patient"],
    ["3 checked in full", "every inclusion + exclusion criteria"],
    ["★ 1 best match", "with its reasoning"],
  ];
  return (
    <ol className="funnel" aria-label="How the shortlist narrows">
      {rows.map(([title, sub], i) => (
        <li key={title} className="funnel-row" style={{ "--i": i }}>
          <span className="funnel-title">{title}</span>
          <span className="funnel-sub">{sub}</span>
        </li>
      ))}
    </ol>
  );
}

// the previews below are illustrations built from the app's own card / badge / verdict styles
function ProfileMock() {
  const fields = [["Age", "55"], ["Sex", "Female"], ["Stage", "IV"], ["HER2", "Positive"], ["ER / PR", "Positive / Negative"], ["ECOG", "1"]];
  return (
    <div className="card mock">
      <h2>Patient</h2>
      <div className="card-body">
        <div className="mock-fields">
          {fields.map(([k, v]) => (
            <div key={k} className="mock-field"><span className="field-label">{k}</span><span className="mock-value">{v}</span></div>
          ))}
        </div>
        <div className="mock-submit"><span className="primary small">Find Candidate Trials</span></div>
      </div>
    </div>
  );
}

function TrialsMock() {
  const criteria = [
    ["met", "Met", "HER2-positive metastatic breast cancer"],
    ["does_not_apply", "Doesn't apply", "Untreated brain metastases"],
    ["unknown", "Unknown", "LVEF ≥ 50% on echocardiogram"],
  ];
  return (
    <div className="mock-stack">
      <div className="card trial chosen mock">
        <h2>#1 <span className="best-label">★ Best match</span></h2>
        <div className="card-body">
          <div className="trial-head">
            <span className="trial-title">Example HER2+ metastatic trial</span>
            <span className="badge needs_review">Needs review</span>
          </div>
          <ul className="mock-criteria">
            {criteria.map(([v, label, text]) => (
              <li key={text}>
                <span className={`verdict ${v}`}><span className="verdict-icon">{VERDICT_ICON[v]}</span>{label}</span>
                <span>{text}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
      <div className="card mock mock-others">
        <div className="card-body">
          {[2, 3].map((n) => (
            <div key={n} className="mock-row"><span className="candidate-rank">#{n}</span><span className="mock-bar" /><span className={`badge ${n === 2 ? "confirmed" : "not_confirmed"}`}>{n === 2 ? "Confirmed" : "Not a match"}</span></div>
          ))}
          <div className="mock-row muted"><span className="candidate-rank">#4</span>… through #10</div>
        </div>
      </div>
    </div>
  );
}

function ReviewMock() {
  return (
    <div className="card mock">
      <h2>Review queue · 1 criterion</h2>
      <div className="card-body">
        <span className="section-label">inclusion</span>
        <p className="criterion-text mock-criterion">LVEF ≥ 50% on echocardiogram within 28 days</p>
        <div className="answer-buttons">
          <span className="answer selected met">Met</span>
          <span className="answer">Not met</span>
          <span className="answer">Still unknown</span>
        </div>
        <div className="mock-status">
          <span className="badge needs_review">Needs review</span>
          <span className="mock-arrow">→</span>
          <span className="badge confirmed">Confirmed</span>
        </div>
      </div>
    </div>
  );
}

const VERDICT_ICON = { met: "✓", does_not_apply: "✓", unknown: "?" };

const lerp = (a, b, t) => a.map((x, i) => Math.round(x + (b[i] - x) * t));
const clamp01 = (x) => Math.min(1, Math.max(0, x));

// on scroll: blends --home-bg / --home-glow between neighbouring scenes around each boundary, and
// gives every scene --d (signed distance from the middle of the window, in window heights) and
// --fade (|d|, 0..1) for the css fade/drift. returns the index of the scene in view (for the rail)
function useSceneBlend(root) {
  const [active, setActive] = useState(0);
  useEffect(() => {
    const el = root.current;
    const scenes = [...el.querySelectorAll(".scene")];
    let frame = null;

    function update() {
      frame = null;
      const vh = window.innerHeight || 1;
      const mid = vh / 2;
      const rects = scenes.map((s) => s.getBoundingClientRect());

      // colors change over the half window height centred on each scene boundary
      let bg = SCENES[0].bg;
      let glow = SCENES[0].glow;
      for (let i = 1; i < rects.length; i++) {
        const t = clamp01((mid - rects[i].top + 0.25 * vh) / (0.5 * vh));
        const eased = t * t * (3 - 2 * t);
        bg = lerp(bg, SCENES[i].bg, eased);
        glow = lerp(glow, SCENES[i].glow, eased);
      }
      el.style.setProperty("--home-bg", bg.join(" "));
      el.style.setProperty("--home-glow", glow.join(" "));

      // a scene taller than the window stays fully visible while it fills the window
      let current = 0;
      rects.forEach((r, i) => {
        const half = Math.min(r.height, vh) / 2;
        const lo = r.top + half;
        const hi = r.bottom - half;
        const d = mid < lo ? (lo - mid) / vh : mid > hi ? (hi - mid) / vh : 0;
        // crisp within 0.25 window heights of the middle, gone ~1 away (neighbours show faintly)
        const fade = clamp01((Math.abs(d) - 0.25) * 1.3);
        scenes[i].style.setProperty("--d", Math.max(-1, Math.min(1, d)).toFixed(3));
        scenes[i].style.setProperty("--fade", fade.toFixed(3));
        if (r.top <= mid) current = i;
      });
      setActive(current);
    }

    const schedule = () => {
      if (frame === null) frame = window.requestAnimationFrame ? window.requestAnimationFrame(update) : (update(), null);
    };
    update();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    return () => {
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      if (frame !== null) window.cancelAnimationFrame?.(frame);
    };
  }, [root]);
  return active;
}
