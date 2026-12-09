import { useEffect, useRef, useState } from "react";

// top-right account button: a user icon that opens a small menu w the signed-in email, My Profile
// (saved results + patients) and Sign out. closes on a click outside it or Escape
export default function AccountMenu({ user, onSignOut, onProfile }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => { if (!ref.current?.contains(e.target)) setOpen(false); };
    const esc = (e) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  return (
    <div className="account" ref={ref}>
      <button type="button" className="account-button" aria-label="Account" aria-haspopup="menu"
        aria-expanded={open} onClick={() => setOpen(!open)}>
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor"
          strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="8" r="4" />
          <path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7" />
        </svg>
      </button>
      {open && (
        <div className="account-menu" role="menu">
          <p className="account-label">Signed in as</p>
          <p className="account-email">{user.email}</p>
          {onProfile && (
            <button type="button" role="menuitem" className="secondary small account-item"
              onClick={() => { setOpen(false); onProfile(); }}>
              My Profile
            </button>
          )}
          {onSignOut && (
            <button type="button" role="menuitem" className="secondary small account-signout"
              onClick={() => { setOpen(false); onSignOut(); }}>
              Sign out
            </button>
          )}
        </div>
      )}
    </div>
  );
}
