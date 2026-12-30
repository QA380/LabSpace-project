"""The LabSpace website: sign-in, the lab buttons, and the terminal connection."""

import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import HTTPConnection

from labs import KINDS, Labs, LabsFull, Student, connect
from signin import GitHub, SignInFailed, SimulatedGitHub

STATIC = Path(__file__).parent / "static"
STDIN, STDOUT, STDERR, RESIZE = b"\x00", 1, 2, b"\x04"  # Kubernetes' channel numbers for a shell connection


class LabChoice(BaseModel):
    kind: str


def create_app(labs: Labs | None, github: GitHub, site: str, secret: str, demo: bool) -> FastAPI:
    simulated = demo and not github.ready
    if simulated:
        github = SimulatedGitHub(site)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if labs:  # the tests bring their own
            yield
        else:
            async with connect() as app.state.labs:
                yield

    def from_our_page(connection: HTTPConnection) -> bool:
        """Browsers say which site a request comes from. Without this, another site could use a student's open lab."""
        return connection.headers.get("origin") == site

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.labs = labs

    @app.middleware("http")
    async def only_our_page_may_change_things(request: Request, call_next):
        if request.method not in ("GET", "HEAD") and not from_our_page(request):
            return JSONResponse({"detail": "This request came from another website."}, 403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-cache"  # after an update, browsers must not mix old and new files
        return response

    # A signed cookie remembers who is signed in, so either copy of the website can answer.
    app.add_middleware(SessionMiddleware, secret_key=secret, session_cookie="labspace", max_age=8 * 3600)

    def signed_in(connection: HTTPConnection) -> Student | None:
        saved = connection.session.get("student")
        if not saved or (saved["id"].startswith("demo-") and not demo):
            return None
        return Student(**saved)

    def current_student(connection: HTTPConnection) -> Student:
        if student := signed_in(connection):
            return student
        raise HTTPException(401, "Please sign in first.")

    def remember(request: Request, student: Student) -> None:
        request.session.clear()
        request.session["student"] = {"id": student.id, "name": student.name}

    offered = {key: kind for key, kind in KINDS.items() if demo or not kind.demo_only}

    @app.get("/")
    def page(request: Request):
        if f"http://{request.headers.get('host')}" != site:
            return RedirectResponse(site + "/")  # for example from 127.0.0.1, where GitHub sign-in can't work
        return FileResponse(STATIC / "index.html")

    @app.get("/healthz")
    def healthy():
        return "ok"

    @app.get("/api/me")
    def me(request: Request):
        student = signed_in(request)
        return {
            "student": student and student.name,
            "github": github.ready,
            "simulated": simulated,
            "demo": demo,
            "labs": [
                {"key": key, "title": k.title, "about": k.about, "minutes": k.minutes} for key, k in offered.items()
            ],
        }

    # Signing in

    @app.get("/login/github")
    def to_github(request: Request):
        if not github.ready:
            raise HTTPException(404, "GitHub sign-in is not set up.")
        request.session["state"] = secrets.token_urlsafe(24)  # proves that the answer belongs to this browser
        return RedirectResponse(github.sign_in_url(request.session["state"]))

    @app.get("/simulated-github")
    def simulated_github():
        if not simulated:
            raise HTTPException(404)
        return FileResponse(STATIC / "simulated-github.html")

    @app.get("/callback/github")
    async def from_github(request: Request, code: str = "", state: str = ""):
        expected = request.session.pop("state", None)
        if not expected or not code or not secrets.compare_digest(state.encode(), expected.encode()):
            return RedirectResponse("/?problem=signin")
        try:
            remember(request, await github.student(code))
        except SignInFailed:
            return RedirectResponse("/?problem=signin")
        return RedirectResponse("/")

    @app.post("/login/demo/{number}", status_code=204)
    def as_test_student(request: Request, number: int):
        if not demo or not 1 <= number <= 9:
            raise HTTPException(404)
        remember(request, Student(f"demo-{number}", f"Test student {number}"))

    @app.post("/logout", status_code=204)
    def sign_out(request: Request):
        request.session.clear()

    # The student's lab

    @app.get("/api/lab")
    async def my_lab(student: Student = Depends(current_student)):
        lab = await app.state.labs.find(student.id)
        if lab is None:
            return {"student": student.name, "state": "none"}
        state = "ready" if lab.pod else "starting"
        return {"student": student.name, "state": state, "title": lab.title, "seconds_left": lab.seconds_left}

    @app.post("/api/lab", status_code=202)
    async def start_lab(choice: LabChoice, student: Student = Depends(current_student)):
        if choice.kind not in offered:
            raise HTTPException(400, "There is no such lab.")
        try:
            await app.state.labs.start(student, choice.kind)
        except LabsFull:
            raise HTTPException(503, "All labs are in use right now. Try again in a few minutes.")

    @app.delete("/api/lab", status_code=204)
    async def end_lab(student: Student = Depends(current_student)):
        await app.state.labs.end(student.id)

    @app.websocket("/api/lab/terminal")
    async def terminal(browser: WebSocket):
        student = signed_in(browser)
        lab = await app.state.labs.find(student.id) if student and from_our_page(browser) else None
        if lab is None or lab.pod is None:
            await browser.close()
            return
        await browser.accept()
        async with app.state.labs.terminal(lab.pod) as shell:
            # Pass data both ways until either side stops.
            both = [asyncio.create_task(keys_to_lab(browser, shell)), asyncio.create_task(output_to_browser(shell, browser))]
            await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
            for task in both:
                task.cancel()
            await asyncio.gather(*both, return_exceptions=True)
        try:
            await browser.close()
        except (RuntimeError, WebSocketDisconnect):
            pass  # the browser had already left

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


async def keys_to_lab(browser: WebSocket, shell) -> None:
    """Bytes are keystrokes. Text is the new size of the window."""
    while True:
        message = await browser.receive()
        if message["type"] == "websocket.disconnect":
            return
        if message.get("bytes"):
            await shell.send_bytes(STDIN + message["bytes"])
        elif message.get("text"):
            size = json.loads(message["text"])
            await shell.send_bytes(RESIZE + json.dumps({"Width": int(size["cols"]), "Height": int(size["rows"])}).encode())


async def output_to_browser(shell, browser: WebSocket) -> None:
    async for message in shell:
        if message.data and message.data[0] in (STDOUT, STDERR):
            await browser.send_bytes(message.data[1:])


def from_settings() -> FastAPI:
    """Used by the real website: settings come from the Kubernetes Secret, made from the .env file."""
    site = os.environ["SITE"]
    github = GitHub(os.environ.get("GITHUB_CLIENT_ID", ""), os.environ.get("GITHUB_CLIENT_SECRET", ""), site)
    return create_app(None, github, site, os.environ["SESSION_SECRET"], os.environ.get("DEMO_MODE") == "on")
