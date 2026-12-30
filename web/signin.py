"""Sign-in with GitHub (OAuth). We learn who the student is; the password stays with GitHub."""

import httpx

from labs import Student


class SignInFailed(Exception):
    pass


class GitHub:
    def __init__(self, client_id: str, client_secret: str, site: str, transport=None):
        self.client_id, self.client_secret = client_id, client_secret
        self.callback = f"{site}/callback/github"
        self.transport = transport  # only used by the tests

    @property
    def ready(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def sign_in_url(self, state: str) -> str:
        """Where to send the student. No scope is requested, so we can only read their public profile."""
        params = {"client_id": self.client_id, "redirect_uri": self.callback, "state": state}
        return str(httpx.URL("https://github.com/login/oauth/authorize", params=params))

    async def student(self, code: str) -> Student:
        """Trade GitHub's one-time code for a token, and use the token once to ask who this is."""
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=10) as web:
                answer = await web.post(
                    "https://github.com/login/oauth/access_token",
                    headers={"Accept": "application/json"},
                    data={
                        "client_id": self.client_id,
                        "client_secret": self.client_secret,
                        "code": code,
                        "redirect_uri": self.callback,
                    },
                )
                token = answer.raise_for_status().json()["access_token"]
                answer = await web.get("https://api.github.com/user", headers={"Authorization": f"Bearer {token}"})
                user = answer.raise_for_status().json()
                return Student(str(user["id"]), user["login"])
        except (httpx.HTTPError, KeyError, ValueError) as problem:
            raise SignInFailed from problem


class SimulatedGitHub(GitHub):
    """For demos without a GitHub account: the same steps, but nothing leaves this Mac and nobody is really checked."""

    ready = True

    def __init__(self, site: str):
        super().__init__("", "", site)
        self.page = f"{site}/simulated-github"

    def sign_in_url(self, state: str) -> str:
        return str(httpx.URL(self.page, params={"state": state}))

    async def student(self, code: str) -> Student:
        return Student("demo-github", "Simulated GitHub user")
