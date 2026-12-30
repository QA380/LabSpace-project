import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import create_app
from labs import Lab, LabsFull
from signin import GitHub

SITE = "http://localhost:8090"


class FakeLabs:
    def __init__(self):
        self.running, self.full = {}, False

    async def find(self, student_id):
        return self.running.get(student_id)

    async def start(self, student, kind):
        if self.full:
            raise LabsFull
        self.running.setdefault(student.id, Lab(kind, "Linux basics", "pod-1", 1200))

    async def end(self, student_id):
        self.running.pop(student_id, None)


def github(login="ana", token="t0ken"):
    def answer(request):
        if request.url.path == "/login/oauth/access_token":
            return httpx.Response(200, json={"access_token": token} if token else {"error": "bad_verification_code"})
        assert request.headers["authorization"] == "Bearer t0ken"
        return httpx.Response(200, json={"id": 4711, "login": login})

    return GitHub("client-id", "client-secret", SITE, transport=httpx.MockTransport(answer))


@pytest.fixture
def labs():
    return FakeLabs()


def browser(labs, demo=True, gh=None):
    app = create_app(labs, gh or GitHub("", "", SITE), SITE, secret="test", demo=demo)
    return TestClient(app, base_url=SITE, headers={"origin": SITE}, follow_redirects=False)


def test_nothing_works_before_sign_in(labs):
    b = browser(labs)
    assert b.get("/api/lab").status_code == 401
    assert b.post("/api/lab", json={"kind": "linux"}).status_code == 401
    assert b.delete("/api/lab").status_code == 401
    with pytest.raises(WebSocketDisconnect):
        with b.websocket_connect("/api/lab/terminal"):
            pass


def test_demo_mode_off_refuses_test_students(labs):
    b = browser(labs, demo=False)
    assert b.post("/login/demo/1").status_code == 404
    assert b.get("/api/me").json()["demo"] is False


def test_demo_cookie_stops_working_when_demo_mode_is_turned_off(labs):
    on = browser(labs)
    on.post("/login/demo/1")
    off = browser(labs, demo=False)
    off.cookies = on.cookies
    assert off.get("/api/lab").status_code == 401


def test_one_minute_lab_only_in_demo_mode(labs):
    assert "minute" in [lab["key"] for lab in browser(labs).get("/api/me").json()["labs"]]
    b = browser(labs, demo=False, gh=github())
    assert "minute" not in [lab["key"] for lab in b.get("/api/me").json()["labs"]]
    sign_in(b)
    assert b.post("/api/lab", json={"kind": "minute"}).status_code == 400


def test_start_find_and_end_a_lab(labs):
    b = browser(labs)
    b.post("/login/demo/1")
    assert b.get("/api/lab").json() == {"student": "Test student 1", "state": "none"}
    assert b.post("/api/lab", json={"kind": "linux"}).status_code == 202
    assert b.post("/api/lab", json={"kind": "linux"}).status_code == 202  # pressed twice
    assert b.get("/api/lab").json() == {"student": "Test student 1", "state": "ready", "title": "Linux basics", "seconds_left": 1200}
    assert b.delete("/api/lab").status_code == 204
    assert b.get("/api/lab").json() == {"student": "Test student 1", "state": "none"}


def test_students_do_not_see_each_others_labs(labs):
    one, two = browser(labs), browser(labs)
    one.post("/login/demo/1")
    two.post("/login/demo/2")
    one.post("/api/lab", json={"kind": "linux"})
    assert two.get("/api/lab").json() == {"student": "Test student 2", "state": "none"}


def test_full_house_is_explained(labs):
    labs.full = True
    b = browser(labs)
    b.post("/login/demo/1")
    answer = b.post("/api/lab", json={"kind": "linux"})
    assert answer.status_code == 503
    assert "in use" in answer.json()["detail"]


def test_unknown_lab(labs):
    b = browser(labs)
    b.post("/login/demo/1")
    assert b.post("/api/lab", json={"kind": "windows"}).status_code == 400


def test_other_websites_are_refused(labs):
    b = browser(labs)
    b.post("/login/demo/1")
    b.post("/api/lab", json={"kind": "linux"})
    evil = {"origin": "http://localhost:9999"}
    assert b.delete("/api/lab", headers=evil).status_code == 403
    assert labs.running
    with pytest.raises(WebSocketDisconnect):
        with b.websocket_connect("/api/lab/terminal", headers=evil):
            pass


def sign_in(b):
    to_github = b.get("/login/github")
    state = httpx.URL(to_github.headers["location"]).params["state"]
    return b.get(f"/callback/github?code=abc&state={state}")


def test_github_sign_in(labs):
    b = browser(labs, demo=False, gh=github())
    assert sign_in(b).headers["location"] == "/"
    assert b.get("/api/me").json()["student"] == "ana"


def test_github_sign_in_with_a_forged_state(labs):
    b = browser(labs, demo=False, gh=github())
    b.get("/login/github")
    assert b.get("/callback/github?code=abc&state=forged").headers["location"] == "/?problem=signin"
    assert b.get("/callback/github?code=abc").headers["location"] == "/?problem=signin"
    assert b.get("/api/me").json()["student"] is None


def test_github_refuses_the_code(labs):
    b = browser(labs, demo=False, gh=github(token=None))
    assert sign_in(b).headers["location"] == "/?problem=signin"
    assert b.get("/api/me").json()["student"] is None


def test_simulated_sign_in_uses_no_account(labs):
    b = browser(labs)
    assert b.get("/api/me").json()["simulated"] is True
    to_page = b.get("/login/github").headers["location"]
    assert to_page.startswith(SITE + "/simulated-github?")  # stays on this Mac
    page = b.get(to_page).text
    assert "Simulated" in page and "<input" not in page  # says what it is, and asks for nothing
    state = httpx.URL(to_page).params["state"]
    assert b.get("/callback/github?code=simulated&state=forged").headers["location"] == "/?problem=signin"
    state = httpx.URL(b.get("/login/github").headers["location"]).params["state"]
    assert b.get(f"/callback/github?code=simulated&state={state}").headers["location"] == "/"
    assert b.get("/api/me").json()["student"] == "Simulated GitHub user"


def test_simulated_sign_in_is_gone_with_real_keys_or_without_demo_mode(labs):
    real = browser(labs, gh=github())
    assert real.get("/api/me").json()["simulated"] is False
    assert real.get("/login/github").headers["location"].startswith("https://github.com/")
    assert real.get("/simulated-github").status_code == 404
    assert browser(labs, demo=False).get("/simulated-github").status_code == 404


def test_github_not_set_up(labs):
    b = browser(labs, demo=False)
    assert b.get("/api/me").json()["github"] is False
    assert b.get("/login/github").status_code == 404


def test_sign_out(labs):
    b = browser(labs)
    b.post("/login/demo/1")
    b.post("/logout")
    assert b.get("/api/me").json()["student"] is None


def test_browsers_check_for_updated_pages(labs):
    assert browser(labs).get("/static/index.html").headers["cache-control"] == "no-cache"


def test_a_website_that_borrows_our_address_is_refused(labs):
    evil = {"host": "evil.example:8090", "origin": "http://evil.example:8090"}
    assert browser(labs).post("/login/demo/1", headers=evil).status_code == 403


def test_other_names_for_this_mac_lead_to_the_real_address(labs):
    # GitHub always returns to localhost, so sign-in has to start there too.
    answer = browser(labs).get("/", headers={"host": "127.0.0.1:8090"})
    assert answer.headers["location"] == SITE + "/"
