#!/usr/bin/env python3
"""Checks LabSpace's promises on the running cluster, in about a minute.

Needs DEMO_MODE=on and no labs running. Usage: python3 check.py
"""
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

SITE = "http://localhost:8090"
results = []


def kube(*args, timeout=30):
    done = subprocess.run(["kubectl", "--context", "labspace", *args], capture_output=True, text=True, timeout=timeout)
    return done.returncode, (done.stdout + done.stderr).strip()


def check(name, passed, detail=""):
    results.append(passed)
    print(("PASS  " if passed else "FAIL  ") + name + (f"  [{detail}]" if detail else ""), flush=True)


class Browser:
    """One signed-in test student."""

    def __init__(self, number=None):
        self.id, self.cookie = f"demo-{number}", ""
        if number:
            self.send("POST", f"/login/demo/{number}")

    def send(self, method, path, body=None):
        headers = {"Origin": SITE, "Cookie": self.cookie, "Content-Type": "application/json"}
        request = urllib.request.Request(SITE + path, json.dumps(body).encode() if body else None, headers, method=method)
        try:
            answer = urllib.request.urlopen(request, timeout=20)
        except urllib.error.HTTPError as problem:
            answer = problem
        if answer.headers.get("Set-Cookie"):
            self.cookie = answer.headers["Set-Cookie"].split(";")[0]
        text = answer.read()
        return answer.status, json.loads(text) if text.startswith(b"{") else None

    def start(self, kind):
        return self.send("POST", "/api/lab", {"kind": kind})[0]

    def state(self):
        return (self.send("GET", "/api/lab")[1] or {}).get("state")

    def wait_ready(self, seconds=45):
        return wait(lambda: self.state() == "ready", seconds)

    def pod(self):
        _, out = kube("-n", "labs", "get", "pods", "-l", f"job-name=lab-{self.id}", "-o", "json")
        live = [p for p in json.loads(out)["items"] if not p["metadata"].get("deletionTimestamp")]
        return live[0]["metadata"]["name"], live[0]["status"].get("podIP")

    def run(self, command, timeout=30):
        return kube("-n", "labs", "exec", self.pod()[0], "--", "bash", "-c", command, timeout=timeout)


def wait(condition, seconds):
    began = time.time()
    while time.time() - began < seconds:
        if condition():
            return round(time.time() - began, 1) or 0.1
        time.sleep(0.5)
    return False


def network(prober, target):
    target.run("nohup python -m http.server 9000 >/dev/null 2>&1 &")
    time.sleep(1)
    get = "import urllib.request as u; u.urlopen('{}', timeout=4)"
    address = f"http://{target.pod()[1]}:9000"
    check("control: the target lab's web server works from inside itself", target.run(f'python -c "{get.format("http://localhost:9000")}"')[0] == 0)
    _, copies = kube("-n", "labspace", "get", "pods", "-o", "name")
    outside = kube("-n", "labspace", "exec", copies.split()[0], "--", "python", "-c", get.format("https://github.com"))[0]
    check("control: containers outside the labs can reach the internet", outside == 0)

    def blocked(name, url):
        out = prober.run(f'python -c "{get.format(url)}"')[1]
        check(f"a lab can't reach {name}", "timed out" in out, next((l for l in out.splitlines() if "Error" in l), "it answered")[:70])

    with ThreadPoolExecutor() as pool:
        list(pool.map(lambda pair: blocked(*pair), [
            ("another lab", address), ("the internet", "https://1.1.1.1"), ("Kubernetes itself", "https://10.96.0.1"),
        ]))


def lockdown(student):
    _, out = student.run("id -u; touch /etc/x; ls /var/run/secrets/kubernetes.io")
    check("a lab isn't root, can't change its system, and holds no Kubernetes key",
          out.startswith("1000") and "Read-only file system" in out and "No such file" in out)
    # Bash itself reports when it isn't allowed to start another process.
    _, out = student.run("for i in $(seq 200); do sleep 5 & done; true")
    check("runaway processes are stopped (limit: 100 per lab)", "fork" in out and "unavailable" in out)


def memory(student):
    restarts = lambda: int(kube("-n", "labs", "get", "pod", student.pod()[0], "-o", "jsonpath={.status.containerStatuses[0].restartCount}")[1])
    before = restarts()
    student.run("echo kept > ~/mine.txt")
    code, _ = student.run("python -c \"x = b'x' * 400_000_000\"")
    back = wait(lambda: restarts() > before and student.run("cat ~/mine.txt") == (0, "kept"), 45)
    check("using too much memory restarts the lab, and its files are still there", code == 137 and bool(back), f"back after {back} s")


def replacement(student):
    before = student.pod()[0]
    kube("-n", "labs", "delete", "pod", before, "--wait=false")
    took = wait(lambda: student.state() == "ready" and student.pod()[0] != before, 60)
    check("a deleted lab container is replaced", bool(took), f"{took} s")


def delete_everything(student):
    student.run("rm -rf ~/* ~/.[!.]*")
    time.sleep(8)
    check("a student who deletes every file still has a working lab", student.state() == "ready" and student.run("echo hello > ~/new.txt && cat ~/new.txt") == (0, "hello"))


def permissions():
    who = "--as=system:serviceaccount:labspace:website"
    may = lambda *what: kube("auth", "can-i", *what, who)[1].split()[-1] == "yes"
    check("the website may manage labs", may("create", "jobs", "-n", "labs"))
    check("the website may not read secrets, create bare pods, or touch other namespaces",
          not any([may("get", "secrets", "-n", "labs"), may("get", "secrets", "-n", "labspace"),
                   may("create", "pods", "-n", "labs"), may("list", "pods", "-n", "default")]))


def main():
    if kube("-n", "labs", "get", "jobs", "-o", "name")[1].startswith("job"):
        sys.exit("Labs are running. End them first; this check uses all 8 places.")
    check("no lab without signing in", Browser().send("GET", "/api/lab")[0] == 401)
    students = [Browser(n) for n in range(1, 10)]
    if students[0].state() != "none":
        sys.exit("Set DEMO_MODE=on in .env, run ./start.sh, and try again.")
    try:
        with ThreadPoolExecutor(16) as pool:
            kinds = ["python"] * 6 + ["linux"] + ["minute"]
            codes = list(pool.map(lambda pair: pair[0].start(pair[1]), zip(students, kinds)))
            minute_began = time.time()
            check("8 students can start a lab at the same time", codes == [202] * 8, str(codes))
            check("the 9th is told that all labs are in use", students[8].start("linux") == 503)
            check("starting twice keeps one lab", students[0].start("linux") == 202 and students[0].send("GET", "/api/lab")[1]["title"] == "Python")
            ready = list(pool.map(lambda s: s.wait_ready(), students[:8]))
            check("all 8 labs are ready", all(ready), f"slowest {max(ready)} s")
            jobs = [pool.submit(network, students[0], students[1]), pool.submit(lockdown, students[2]),
                    pool.submit(memory, students[3]), pool.submit(replacement, students[4]),
                    pool.submit(delete_everything, students[6]), pool.submit(permissions)]
            for job in jobs:
                job.result()
            students[5].send("DELETE", "/api/lab")
            students[5].start("linux")
            check("a new lab can start right after ending one", students[5].wait_ready() and students[5].send("GET", "/api/lab")[1]["title"] == "Linux basics")

            copy = kube("-n", "labspace", "get", "pods", "-o", "name")[1].split()[0]
            kube("-n", "labspace", "delete", copy, "--wait=false")
            answers = [Browser().send("GET", "/healthz")[0] for _ in range(20) if not time.sleep(0.1)]
            check("the site keeps answering when one copy is killed", answers == [200] * 20)

            kube("-n", "labspace", "scale", "deployment/website", "--replicas=0")
            gone = lambda: "NotFound" in kube("-n", "labs", "get", "job", "lab-demo-8")[1]
            early = gone()
            wait(gone, 75)
            check("the one-minute lab is removed on time while the website is switched off",
                  not early and gone(), f"{time.time() - minute_began:.0f} s after starting")
    finally:
        kube("-n", "labspace", "scale", "deployment/website", "--replicas=2")
        kube("-n", "labspace", "rollout", "status", "deployment/website", "--timeout=60s", timeout=70)
        kube("-n", "labs", "delete", "jobs", *[f"lab-demo-{n}" for n in range(1, 10)], "--ignore-not-found")
    print(f"\n{sum(results)} of {len(results)} checks passed")
    sys.exit(0 if all(results) else 1)


main()
