#!/bin/bash
# Start LabSpace, or update it after a change. Safe to run again at any time.
set -euo pipefail
cd "$(dirname "$0")"
kube() { kubectl --context labspace "$@"; }

docker info >/dev/null 2>&1 || { echo "Docker isn't running. Open Docker Desktop, then run this again."; exit 1; }

if [ ! -e .env ]; then
  (umask 077 && cp .env.example .env)
  echo "Created .env. Add your GitHub OAuth app there, or set DEMO_MODE=on."
fi
if ! grep -q '^SESSION_SECRET=.' .env; then
  printf '\nSESSION_SECRET=%s\n' "$(openssl rand -hex 32)" >> .env  # an empty one would let anyone forge a sign-in
fi

if ! minikube -p labspace status >/dev/null 2>&1; then
  echo "Starting Kubernetes. The first time takes a few minutes."
  selected=$(kubectl config current-context 2>/dev/null || true)
  # calico: the network plugin that enforces "no network". keep-context: leave your other clusters selected.
  minikube start -p labspace --driver=docker --cni=calico --cpus=4 --memory=4096 --keep-context \
    --ports=127.0.0.1:8090:30090 --extra-config=kubelet.pod-max-pids=100
  # minikube ignores keep-context when it restarts an existing cluster, so select the previous one again.
  if [ -n "$selected" ]; then kubectl config use-context "$selected" >/dev/null; fi
fi

echo "Building the images."
logs=$(mktemp -d)
build() {  # name, Dockerfile, folder
  local log="$logs/$2.log"
  minikube -p labspace image build -t "$1" -f "$2" "$3" >"$log" 2>&1 || true
  grep -q "naming to .*$1 done" "$log" && return  # minikube reports success even when a build fails
  tail -20 "$log"
  if minikube -p labspace image ls | grep -q "$1"; then
    echo "WARNING: could not build $1 (see above). Using the version built earlier."
  else
    echo "Could not build $1 (see above)."
    return 1
  fi
}
build labspace/lab-linux:1 linux.Dockerfile labs & linux=$!
build labspace/lab-python:1 python.Dockerfile labs & python=$!
build labspace/website:1 Dockerfile web & website=$!
wait $linux; wait $python; wait $website

echo "Setting up LabSpace."
kube apply -f k8s/labs.yaml -f k8s/website.yaml
kube -n labspace create secret generic website --from-env-file=.env --dry-run=client -o yaml | kube apply -f -
kube -n labspace rollout restart deployment/website
kube -n labspace rollout status deployment/website --timeout=120s
echo "Ready: http://localhost:8090"
