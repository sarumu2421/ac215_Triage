// runs before every test file: adds DOM matchers (toBeInTheDocument, toBeDisabled, ...) and
// unmounts whatever a test rendered, so tests don't see each other's components
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// jsdom has no scrolling; App calls window.scrollTo when switching pages
window.scrollTo = () => {};
