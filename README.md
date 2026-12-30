# LabSpace

## 👤 Submitted by

| | |
| --- | --- |
| **Name** | `WRITE YOUR NAME HERE` |
| **Student ID** | `WRITE YOUR STUDENT ID HERE` |

---

A private Linux terminal for every student, in the browser, with one click. It is deleted when time runs out.

- **Kubernetes** starts, limits, repairs, separates and ends the labs.
- **Docker** makes every lab the same.
- **OAuth** (GitHub) says who a student is, without LabSpace seeing a password.

Presentation: [LabSpace.pptx](LabSpace.pptx), with the
presenter's script in the notes.

## Start

You need Docker Desktop (running), minikube and kubectl.

```bash
./start.sh
```

Then open http://localhost:8090. Run `./start.sh` again after changing code or settings. `./stop.sh` stops it and frees the memory.
LabSpace has its own cluster, `labspace`, so your other clusters are not touched.

## Turn on GitHub sign-in

1. On GitHub: Settings → Developer settings → OAuth Apps → New OAuth App.
2. Homepage URL: `http://localhost:8090`. Authorization callback URL: `http://localhost:8090/callback/github`.
3. On the app's page, choose "Generate a new client secret".
4. Run `./set-github.sh` and paste the client ID and the secret. It saves them in `.env` and updates LabSpace. Never share that file.

`DEMO_MODE=on` in `.env` adds nine test students and a one-minute lab. Turn it off when the demo is over.

In demo mode without GitHub keys, the GitHub button is a labelled simulation: it goes through the same steps (including the
`state` check) on this Mac, but uses no account and doesn't check who anyone is.

## Demo

Each student needs a separate sign-in, so use a normal window, a private window and a second browser.

1. **Student 3:** start the one-minute lab and leave it open.
2. **Students 1 and 2:** start the Python lab. Student 1 finds their address and starts a web server:
   ```
   hostname -I
   python -m http.server 9000
   ```
   Student 2 tries to reach it (replace ADDRESS) and gets `blocked`:
   ```
   timeout 3 bash -c 'echo > /dev/tcp/ADDRESS/9000' && echo reached || echo blocked
   ```
3. **Destroy Student 1's lab** from your own terminal. It is back in about 10 seconds:
   ```bash
   kubectl --context labspace -n labs delete pod -l job-name=lab-demo-1
   ```
4. **Back to Student 3:** the time is up and the lab is gone.

To watch Kubernetes work: `kubectl --context labspace -n labs get pods --watch`

## Files

| File | What it does |
| --- | --- |
| `web/labs.py` | Starts, finds, ends and connects to labs through Kubernetes |
| `web/signin.py` | GitHub sign-in |
| `web/app.py` | The website: pages, sign-in cookie, lab buttons, terminal connection |
| `web/static/` | What students see |
| `labs/` | The Docker images for the labs, and their practice files |
| `k8s/labs.yaml` | The rules for labs: 8 at most, no network, never root |
| `k8s/website.yaml` | Two copies of the website, and what it is allowed to do |
| `LabSpace.pptx` | The presentation |

To add a lab: write `labs/<name>.Dockerfile`, add a line to `KINDS` in `web/labs.py`, and a `build` line to `start.sh`.

## Tests

```bash
docker build --target test web
```

```bash
python3 check.py
```

The first tests the code. The second tests the running cluster in about a minute (demo mode on, no labs running): limits, separation,
repair, and ending labs on time while the website is off.

## Limits

- Containers share the machine's kernel, so they are separated less strongly than virtual machines.
- It runs on one computer and is only reachable from it.
- Files are deleted with the lab. A lab that Kubernetes has to replace also starts with fresh files.
- A lab has one screen. In two windows side by side, they take it from each other.

## Credits

FastAPI, kubernetes_asyncio, xterm.js, tmux, Calico, minikube.
