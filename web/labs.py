"""Labs: starting, finding, ending and connecting to them. Kubernetes does the work and remembers which labs exist."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

from kubernetes_asyncio import client, config
from kubernetes_asyncio.client.exceptions import ApiException
from kubernetes_asyncio.stream import WsApiClient

NAMESPACE = "labs"
RETRY_SECONDS = 1
SHELL = ["tmux", "-u", "-f", "/etc/lab-tmux.conf", "new-session", "-A", "-D", "-s", "lab"]


@dataclass(frozen=True)
class Kind:
    title: str
    about: str
    image: str
    minutes: int = 30
    demo_only: bool = False


KINDS = {
    "linux": Kind("Linux basics", "Files, searching and processes on a small Debian system.", "labspace/lab-linux:1"),
    "python": Kind("Python", "Python 3.13 with three small programs to run and change.", "labspace/lab-python:1"),
    "minute": Kind("One-minute lab", "Linux basics, deleted after a minute.", "labspace/lab-linux:1", 1, demo_only=True),
}


@dataclass(frozen=True)
class Student:
    id: str
    name: str


@dataclass(frozen=True)
class Lab:
    kind: str
    title: str
    pod: str | None  # None while the container is still starting
    seconds_left: int


class LabsFull(Exception):
    """Kubernetes refused another lab because the quota is used up."""


def job_name(student_id: str) -> str:
    return f"lab-{student_id}"


def job_for(student: Student, kind: str) -> dict:
    """The order we give Kubernetes: one locked-down container, ended after a fixed time."""
    lab = KINDS[kind]
    labels = {"app": "lab", "kind": kind}
    return {
        "metadata": {"name": job_name(student.id), "labels": labels, "annotations": {"student": student.name}},
        "spec": {
            "activeDeadlineSeconds": lab.minutes * 60,  # Kubernetes stops the lab...
            "ttlSecondsAfterFinished": 0,  # ...and removes it
            "backoffLimit": 20,  # how often a crashed lab may come back
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "restartPolicy": "OnFailure",
                    "hostname": "lab",
                    "terminationGracePeriodSeconds": 1,
                    "automountServiceAccountToken": False,  # a lab gets no key to Kubernetes
                    "enableServiceLinks": False,
                    "securityContext": {
                        "runAsNonRoot": True,
                        "runAsUser": 1000,
                        "fsGroup": 1000,
                        "seccompProfile": {"type": "RuntimeDefault"},
                    },
                    "containers": [
                        {
                            "name": "lab",
                            "image": lab.image,
                            "imagePullPolicy": "Never",  # built on this Mac, never downloaded
                            "startupProbe": {  # asked only until the first yes: students may delete this file later
                                "exec": {"command": ["test", "-e", "/home/student/.lab-ready"]},
                                "periodSeconds": 1,
                                "failureThreshold": 30,
                            },
                            "resources": {
                                "requests": {"cpu": "50m", "memory": "64Mi"},
                                "limits": {"cpu": "500m", "memory": "256Mi", "ephemeral-storage": "128Mi"},
                            },
                            "securityContext": {
                                "allowPrivilegeEscalation": False,
                                "readOnlyRootFilesystem": True,
                                "capabilities": {"drop": ["ALL"]},
                            },
                            "volumeMounts": [
                                {"name": "home", "mountPath": "/home/student"},
                                {"name": "tmp", "mountPath": "/tmp"},
                            ],
                        }
                    ],
                    "volumes": [
                        {"name": "home", "emptyDir": {"sizeLimit": "64Mi"}},
                        {"name": "tmp", "emptyDir": {"sizeLimit": "32Mi"}},
                    ],
                },
            },
        },
    }


def describe(job: client.V1Job, pods: list[client.V1Pod], now: datetime) -> Lab | None:
    """Turn what Kubernetes knows into what the page shows. None means there is no usable lab."""
    ended = any(c.type in ("Complete", "Failed") and c.status == "True" for c in job.status.conditions or [])
    if ended or job.metadata.deletion_timestamp:
        return None
    started = job.status.start_time or job.metadata.creation_timestamp
    seconds_left = int(job.spec.active_deadline_seconds - (now - started).total_seconds())
    if seconds_left <= 0:
        return None
    ready = (pod.metadata.name for pod in pods if not pod.metadata.deletion_timestamp and is_ready(pod))
    kind = job.metadata.labels["kind"]
    return Lab(kind, KINDS[kind].title, next(ready, None), seconds_left)


def is_ready(pod: client.V1Pod) -> bool:
    return any(c.type == "Ready" and c.status == "True" for c in pod.status.conditions or [])


class Labs:
    def __init__(self, jobs, pods, exec_pods):
        self.jobs, self.pods, self.exec_pods = jobs, pods, exec_pods

    async def find(self, student_id: str) -> Lab | None:
        try:
            job = await self.jobs.read_namespaced_job(job_name(student_id), NAMESPACE)
        except ApiException as problem:
            if problem.status == 404:
                return None
            raise
        # The uid makes sure we never pick up a container left over from the student's previous lab.
        selector = f"batch.kubernetes.io/controller-uid={job.metadata.uid}"
        pods = await self.pods.list_namespaced_pod(NAMESPACE, label_selector=selector)
        return describe(job, pods.items, datetime.now(timezone.utc))

    async def start(self, student: Student, kind: str) -> None:
        for attempt in range(10):
            try:
                await self.jobs.create_namespaced_job(NAMESPACE, job_for(student, kind))
                return
            except ApiException as problem:
                full = problem.status == 403 and "exceeded quota" in str(problem.body)
                if not full and problem.status != 409:  # 409: a job with this name exists
                    raise
            if await self.find(student.id):
                return  # the student already has a lab, so keep it
            if full and attempt == 2:
                raise LabsFull
            await asyncio.sleep(RETRY_SECONDS)  # an old lab may still be being removed
        raise TimeoutError("the previous lab was not removed in time")

    async def end(self, student_id: str) -> None:
        try:
            await self.jobs.delete_namespaced_job(job_name(student_id), NAMESPACE, propagation_policy="Background")
        except ApiException as problem:
            if problem.status != 404:
                raise

    @asynccontextmanager
    async def terminal(self, pod: str):
        """A live connection to the lab's shell. Each message starts with one byte saying what it carries."""
        connection = await self.exec_pods.connect_get_namespaced_pod_exec(
            pod, NAMESPACE, command=SHELL, stdin=True, stdout=True, stderr=True, tty=True, _preload_content=False
        )
        async with connection as shell:
            yield shell


@asynccontextmanager
async def connect():
    """Log in to Kubernetes with the website's own service account."""
    config.load_incluster_config()
    async with client.ApiClient() as api, WsApiClient() as ws_api:
        yield Labs(client.BatchV1Api(api), client.CoreV1Api(api), client.CoreV1Api(ws_api))
