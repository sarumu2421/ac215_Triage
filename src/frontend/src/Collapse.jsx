// a section that slides open / closed instead of appearing and disappearing (styles.css .collapse).
// stays in the page while closed, but hidden from screen readers and the keyboard.
// used by the trial cards (App.jsx) and the profile page's cards (Profile.jsx)
export default function Collapse({ open, children }) {
  return (
    <div className={open ? "collapse open" : "collapse"} aria-hidden={!open}>
      <div className="collapse-inner">{children}</div>
    </div>
  );
}
