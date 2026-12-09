// component tests for the top-right account menu: the user icon opens a card w the email + Sign out
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import AccountMenu from "../AccountMenu.jsx";

const USER = { email: "coordinator@example.org" };

function setup(onSignOut = vi.fn()) {
  const user = userEvent.setup();
  render(<><AccountMenu user={USER} onSignOut={onSignOut} /><p>somewhere else on the page</p></>);
  return { user, onSignOut, icon: screen.getByRole("button", { name: "Account" }) };
}

describe("AccountMenu", () => {
  it("shows only the icon until clicked, then the email", async () => {
    const { user, icon } = setup();
    expect(screen.queryByText(USER.email)).not.toBeInTheDocument();
    expect(icon).toHaveAttribute("aria-expanded", "false");
    await user.click(icon);
    expect(icon).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("menu")).toHaveTextContent(`Signed in as${USER.email}`);
    await user.click(icon);  // the icon toggles it closed again
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("closes on a click outside it or Escape", async () => {
    const { user, icon } = setup();
    await user.click(icon);
    await user.click(screen.getByText("somewhere else on the page"));
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    await user.click(icon);
    await user.click(screen.getByText(USER.email));  // a click inside keeps it open
    expect(screen.getByRole("menu")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("Sign out signs out and closes the menu", async () => {
    const { user, icon, onSignOut } = setup();
    await user.click(icon);
    await user.click(screen.getByRole("menuitem", { name: "Sign out" }));
    expect(onSignOut).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });
});

describe("AccountMenu: My Profile", () => {
  it("opens the profile and closes the menu", async () => {
    const onProfile = vi.fn();
    const user = userEvent.setup();
    render(<AccountMenu user={USER} onSignOut={vi.fn()} onProfile={onProfile} />);
    await user.click(screen.getByRole("button", { name: "Account" }));
    await user.click(screen.getByRole("menuitem", { name: "My Profile" }));
    expect(onProfile).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });
});
