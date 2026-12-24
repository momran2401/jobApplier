"""Merging a new Connections.csv, telling staff from students, and matching people to employers. Everyone here is made up."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from jobapplier import connections as C
from jobapplier.app import create_app
from jobapplier.networking import Networking
from jobapplier.store import Store
from jobapplier.workflow import Workflow

FULL = "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
BARE = 'Notes:\n"This file contains your LinkedIn connections."\n\nFirst Name,Last Name,URL,Connected On\n'
OCTOBER = FULL + """Ana,Lopez,https://www.linkedin.com/in/ana,ana@example.com,Acme Industries,Firmware Engineer,12 Mar 2024
Bo,Chen,https://www.linkedin.com/in/bo,,Other Corp,Software Engineer Intern,01 Jan 2024
Cy,Diaz,https://www.linkedin.com/in/cy,,Acme,Recruiter,02 Sep 2026
Di,Eze,https://www.linkedin.com/in/di,,,,03 Sep 2026
"""
DECEMBER = BARE + """Ana,Lopez,https://www.linkedin.com/in/ana,12 Mar 2024
Bo,Chen,https://www.linkedin.com/in/bo-chen-new,01 Jan 2024
Di,Eze,https://www.linkedin.com/in/di,03 Sep 2026
Flo,Gray,https://www.linkedin.com/in/flo,20 Dec 2026
,,,20 Dec 2026
"""


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


@pytest.fixture
def net(store):
    return Networking(store, None, Workflow(store, type("B", (), {"lock": asyncio.Lock()})(), None))


def acme(store):
    job, _ = store.add_job("https://careers.acme.com/jobs/1")
    store.update(job["id"], {"company": "Acme"}, invalidate=False)
    store.link_job_company(job["id"])


def rows(store):
    return {r["name"]: r for r in store.get("connections")["rows"]}


def test_a_file_without_companies_keeps_the_ones_already_saved(store, net):
    net.import_connections(OCTOBER.encode())
    r = net.import_connections(DECEMBER.encode())
    assert (r["count"], r["new"], r["hidden"], r["relinked"], r["unknown"], r["details"]) == (4, 1, 1, 1, 2, False)
    saved = rows(store)
    assert saved["Ana Lopez"]["company"] == "Acme Industries" and saved["Ana Lopez"]["email"] == "ana@example.com"
    assert saved["Ana Lopez"]["details_at"] == "2026-09-03"  # the old file's date, not today's
    assert saved["Bo Chen"]["url"].endswith("/bo-chen-new") and saved["Bo Chen"]["company"] == "Other Corp"
    assert saved["Cy Diaz"]["missing_since"] and saved["Cy Diaz"]["company"] == "Acme"  # hidden, never deleted
    assert not saved["Flo Gray"]["company"] and not saved["Flo Gray"]["details_at"]
    assert net.connections_info()["count"] == 4


def test_the_same_or_an_older_file_again_changes_nothing(store, net):
    net.import_connections(OCTOBER.encode())
    net.import_connections(DECEMBER.encode())
    before = rows(store)
    again = net.import_connections(DECEMBER.encode())
    assert again["new"] == again["hidden"] == again["updated"] == 0 and rows(store) == before
    older = net.import_connections(OCTOBER.encode())
    assert older["older_file"] and rows(store) == before


def test_lists_saved_before_dates_were_kept_get_the_import_date(store, net):
    store.set("connections", {"imported_at": "2026-10-10T00:00:00+00:00", "count": 1, "rows": [
        {"name": "Ana Lopez", "url": "https://www.linkedin.com/in/ana", "email": "", "company": "Acme", "position": "Engineer", "connected_on": "12 Mar 2024"}]})
    net.import_connections(DECEMBER.encode())
    assert rows(store)["Ana Lopez"]["details_at"] == "2026-10-10" and rows(store)["Ana Lopez"]["company"] == "Acme"


def test_dates_saved_by_a_spreadsheet_still_identify_people_and_file_age(store, net):
    """Excel and Numbers rewrite 01 Jan 2024 as 1-Jan-24."""
    text = OCTOBER
    for a, b in (("12 Mar 2024", "12-Mar-24"), ("01 Jan 2024", "1-Jan-24"), ("02 Sep 2026", "2-Sep-26"), ("03 Sep 2026", "3-Sep-26")):
        text = text.replace(a, b)
    net.import_connections(text.encode())
    r = net.import_connections(DECEMBER.encode())
    assert (r["relinked"], r["new"], r["hidden"]) == (1, 1, 1) and rows(store)["Bo Chen"]["company"] == "Other Corp"
    assert net.import_connections(text.encode())["older_file"]


def test_people_who_come_back_are_shown_again(store, net):
    net.import_connections(OCTOBER.encode())
    net.import_connections(DECEMBER.encode())
    net.import_connections((DECEMBER + "Cy,Diaz,https://www.linkedin.com/in/cy,02 Sep 2026\n").encode())
    assert "missing_since" not in rows(store)["Cy Diaz"]


def test_new_titles_reach_the_networking_list_and_notes_and_drafts_stay(store, net):
    acme(store)
    net.import_connections(OCTOBER.encode())
    ana = next(p for p in store.people() if p["name"] == "Ana Lopez")
    net.update_person(ana["id"], {"note": "Met at the career fair", "draft_text": "Hi Ana"})
    r = net.import_connections(OCTOBER.replace("Firmware Engineer,12", "Firmware Manager,12").encode())
    after = store.person(ana["id"])
    assert r["updated"] == 1 and after["headline"] == "Firmware Manager"
    assert after["note"] == "Met at the career fair" and after["draft"]["text"] == "Hi Ana"
    net.import_connections(OCTOBER.replace("Acme Industries,Firmware Engineer", "Elsewhere,Firmware Manager").encode())
    moved = store.person(ana["id"])
    assert (moved["company"], moved["company_id"]) == ("Elsewhere", None) and moved["note"]


def test_details_you_type_in_survive_every_later_file(store, net):
    net.import_connections(OCTOBER.encode())
    C.edit(store, "https://linkedin.com/in/di/", "Acme", "Test Engineer")
    net.import_connections(OCTOBER.replace("/di,,,,", "/di,,Wrong,Wrong,").encode())
    assert rows(store)["Di Eze"]["company"] == "Acme" and rows(store)["Di Eze"]["edited"]
    with pytest.raises(KeyError):
        C.edit(store, "https://linkedin.com/in/nobody", "Acme", "")


@pytest.mark.parametrize("title", ["Software Engineer Intern", "Internship", "Co-op, Hardware", "Coop Engineer", "Incoming Software Engineer", "Undergraduate Researcher",
                                   "Graduate Student", "Student", "Undergraduate Research Assistant", "Teaching Assistant", "Research Fellow", "Summer Engineering Analyst"])
def test_students_and_interns(title):
    assert C.kind(title) == "student"


@pytest.mark.parametrize("title", ["Technical Fellow", "Senior Fellow", "Internal Tools Engineer", "International Sales Manager", "Intern Recruiter", "Internship Program Manager",
                                   "Cooperative Banking Manager", "Director of Student Success", "Research Assistant Professor", "Postdoctoral Research Fellow", "Engineer"])
def test_staff_are_not_mistaken_for_students(title):
    assert C.kind(title) == "staff"


def test_a_blank_title_is_unknown_not_a_student():
    assert C.kind("") == C.kind(None) == "unknown"


@pytest.mark.parametrize("job, person, how", [
    ("JPMorgan Chase & Co.", "JPMorganChase", "exact"), ("The Boeing Company", "Boeing", "exact"), ("NIST", "National Institute of Standards and Technology (NIST)", "exact"),
    ("NASA", "NASA - National Aeronautics and Space Administration", "exact"), ("Amazon", "Amazon Web Services (AWS)", "similar"),
    ("General Motors", "General Dynamics", ""), ("Applied Materials", "Applied", ""), ("Meta", "Metabolix", ""), ("Arm", "Armor Defense", "")])
def test_company_names(job, person, how):
    assert C.match(C.variants(job), C.variants(person)) == how


def test_people_beside_a_job_staff_first_recruiters_on_top(store, net):
    net.import_connections((OCTOBER + "Hal,Ito,https://www.linkedin.com/in/hal,,Acme,Hardware Intern,03 Sep 2026\nIvy,Jo,https://www.linkedin.com/in/ivy,,Acme,,03 Sep 2026\n").encode())
    found = C.by_company(store, {"Acme", "Nowhere Labs", ""})
    assert list(found) == ["Acme"]
    assert [(p["name"], p["kind"]) for p in found["Acme"]] == [("Cy Diaz", "staff"), ("Ana Lopez", "staff"), ("Ivy Jo", "unknown"), ("Hal Ito", "student")]
    assert "email" not in found["Acme"][0]


def test_routes(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        h = {"x-workspace-token": client.get("/api/bootstrap").json()["token"]}
        for text in (OCTOBER, DECEMBER):
            assert client.post("/api/networking/connections", headers=h, files={"file": ("Connections.csv", text.encode(), "text/csv")}).status_code == 200
        assert client.get("/api/connections", headers={"x-workspace-token": "wrong"}).status_code == 401
        found = client.get("/api/connections?unknown=true", headers=h).json()
        assert found["total"] == 2 and found["info"]["count"] == 4
        r = client.patch("/api/connections", headers=h, json={"url": "https://www.linkedin.com/in/flo", "company": "Acme", "position": "Engineer"})
        assert r.json()["edited"] and client.get("/api/connections?q=flo acme", headers=h).json()["total"] == 1
        assert client.patch("/api/connections", headers=h, json={"url": "https://x.example/none"}).status_code == 404
        assert client.get("/api/fresh", headers=h).json()["connections"] == {}
