# test_e2e.py - end-to-end (system) tests: a real browser (chromium, via playwright) clicks through
# the website like a coordinator would. same docker-compose.ci.yml app as tests/integration:
# frontend -> api -> postgres w tests/integration/seed.sql, fake gemini instead of vertex ai.
# the `page` argument = a fresh browser tab, given by the pytest-playwright plugin
# run (app already up, see .github/workflows/ci.yml for the one-time browser install):
#   uvx --with pytest-playwright==0.10.0 --with playwright==1.65.2 pytest tests/e2e
import os

from playwright.sync_api import Page, expect

FRONTEND = os.environ.get("FRONTEND_URL", "http://localhost:3000")


def open_profile(page):
    # the site opens on the homepage -> go to step 1 through its tab in the top bar
    page.goto(FRONTEND)
    page.get_by_role("button", name="Patient Profile", exact=True).click()


def load_patient(page, patient_id):
    open_profile(page)
    # the dropdown fills from GET /api/patients after the page loads -> wait for the option
    expect(page.locator(f"option[value={patient_id}]")).to_be_attached()
    page.get_by_label("Load synthetic patient").select_option(patient_id)
    expect(page.get_by_role("heading", name=f"Patient #{patient_id}")).to_be_visible()


def test_synthetic_patient_gets_matched(page: Page):
    # main user flow: load a patient -> Find Candidate Trials -> see the best match
    load_patient(page, "P002")
    page.get_by_role("button", name="Find Candidate Trials").click()
    expect(page.get_by_role("heading", name="Candidate Trials")).to_be_visible()
    card = page.locator("section.trial.chosen")
    expect(card).to_contain_text("HER2 Integration Trial")
    expect(card).to_contain_text("★ Best match")
    expect(card.locator(".badge")).to_have_text("Confirmed")
    # the 18-40 trial was filtered out by age (54) -> not shown anywhere
    expect(page.get_by_text("Young Adults Integration Trial")).to_have_count(0)


def test_criteria_verdicts_are_shown(page: Page):
    # expanding "Inclusion criteria" on the best match shows each criterion w its verdict
    load_patient(page, "P002")
    page.get_by_role("button", name="Find Candidate Trials").click()
    card = page.locator("section.trial.chosen")
    card.get_by_text("Inclusion criteria (2)").click()
    expect(card.get_by_text("HER2-positive metastatic breast cancer")).to_be_visible()
    expect(card.locator(".verdict.met")).to_have_count(2)


def test_empty_form_says_what_is_missing(page: Page):
    # error state: submitting w/o the required fields stays on the form + lists what's missing
    open_profile(page)
    page.get_by_role("button", name="Find Candidate Trials").click()
    expect(page.get_by_text("required fields empty")).to_be_visible()
    expect(page.get_by_role("heading", name="New patient")).to_be_visible()


def test_homepage_leads_to_each_step(page: Page):
    # the site opens on the homepage; its buttons open each step and the "Triage" wordmark comes back
    page.goto(FRONTEND)
    expect(page.get_by_role("heading", name="Find the right trial for every patient.")).to_be_visible()
    page.get_by_role("button", name="Start with a patient →").click()
    expect(page.get_by_role("heading", name="New patient")).to_be_visible()
    page.get_by_role("button", name="Triage home").click()
    page.get_by_role("button", name="Open Candidate Trials →").click()
    expect(page.get_by_text("Fill in a patient profile and click Find Candidate Trials.")).to_be_visible()
    page.get_by_role("button", name="Triage home").click()
    page.get_by_role("button", name="Open Review Queue →").click()
    expect(page.get_by_text("Find candidate trials for a patient first", exact=False)).to_be_visible()


def test_homepage_background_blends_while_scrolling(page: Page):
    # the scroll effect (useSceneBlend in Home.jsx): the background is white at the top and turns
    # into the dark closing section's color once that section is scrolled into view
    page.goto(FRONTEND)
    home = page.locator(".home")
    expect(home).to_have_css("background-color", "rgb(255, 255, 255)")
    page.get_by_role("button", name="Get started section").click()
    expect(page.locator(".rail-dot.active")).to_have_attribute("aria-label", "Get started section")
    expect(home).to_have_css("background-color", "rgb(34, 34, 34)")
