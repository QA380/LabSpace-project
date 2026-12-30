import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from kubernetes_asyncio import client
from kubernetes_asyncio.client.exceptions import ApiException

import labs
from labs import KINDS, Labs, LabsFull, Student, describe, job_for

ANA = Student("4711", "ana")
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def job(minutes_ago=10, **status):
    started = NOW - timedelta(minutes=minutes_ago)
    return client.V1Job(
        metadata=client.V1ObjectMeta(name="lab-4711", uid="job-1", labels={"kind": "linux"}, creation_timestamp=started),
        spec=client.V1JobSpec(active_deadline_seconds=1800, template=client.V1PodTemplateSpec()),
        status=client.V1JobStatus(start_time=started, **status),
    )


def pod(name, ready=True, dying=False):
    return client.V1Pod(
        metadata=client.V1ObjectMeta(name=name, deletion_timestamp=NOW if dying else None),
        status=client.V1PodStatus(
            phase="Running", conditions=[client.V1PodCondition(type="Ready", status="True" if ready else "False")]
        ),
    )


def test_job_is_named_after_the_student_so_there_can_only_be_one():
    assert job_for(ANA, "linux")["metadata"]["name"] == "lab-4711"


def test_kubernetes_ends_and_removes_the_lab():
    spec = job_for(ANA, "linux")["spec"]
    assert spec["activeDeadlineSeconds"] == 30 * 60
    assert spec["ttlSecondsAfterFinished"] == 0
    assert job_for(ANA, "minute")["spec"]["activeDeadlineSeconds"] == 60


def test_lab_is_locked_down():
    pod_spec = job_for(ANA, "python")["spec"]["template"]["spec"]
    box = pod_spec["containers"][0]
    assert box["image"] == KINDS["python"].image
    assert box["resources"]["limits"] == {"cpu": "500m", "memory": "256Mi", "ephemeral-storage": "128Mi"}
    assert box["securityContext"]["readOnlyRootFilesystem"] is True
    assert box["securityContext"]["allowPrivilegeEscalation"] is False
    assert box["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    assert pod_spec["securityContext"]["runAsNonRoot"] is True
    assert pod_spec["automountServiceAccountToken"] is False


def test_describe_a_running_lab():
    lab = describe(job(minutes_ago=10), [pod("lab-4711-a")], NOW)
    assert (lab.title, lab.pod, lab.seconds_left) == ("Linux basics", "lab-4711-a", 20 * 60)


def test_describe_skips_a_dying_container():
    assert describe(job(), [pod("old", dying=True), pod("new")], NOW).pod == "new"
    assert describe(job(), [pod("old", dying=True)], NOW).pod is None


def test_describe_a_lab_that_is_still_starting():
    assert describe(job(), [pod("a", ready=False)], NOW).pod is None
    assert describe(job(), [], NOW).pod is None


@pytest.mark.parametrize("kind", ["Failed", "Complete"])
def test_a_finished_lab_is_no_lab(kind):
    finished = job(conditions=[client.V1JobCondition(type=kind, status="True")])
    assert describe(finished, [pod("a")], NOW) is None


def test_a_lab_past_its_time_is_no_lab():
    assert describe(job(minutes_ago=30), [pod("a")], NOW) is None


class FakeJobs:
    """Answers create_namespaced_job with the given errors, one per call, then succeeds."""

    def __init__(self, *errors):
        self.errors, self.calls = list(errors), 0

    async def create_namespaced_job(self, namespace, body):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)


def error(status, body=""):
    problem = ApiException(status=status)
    problem.body = body
    return problem


def start(jobs, existing=None, monkeypatch=None):
    service = Labs(jobs=jobs, pods=None, exec_pods=None)

    async def find(student_id):
        return existing

    service.find = find
    asyncio.run(service.start(ANA, "linux"))


def test_starting_twice_keeps_the_first_lab():
    jobs = FakeJobs(error(409))
    start(jobs, existing="a lab")
    assert jobs.calls == 1


def test_starting_while_the_old_lab_is_being_removed_tries_again(monkeypatch):
    monkeypatch.setattr(labs, "RETRY_SECONDS", 0)
    jobs = FakeJobs(error(409), error(409))
    start(jobs, existing=None)
    assert jobs.calls == 3


FULL = "forbidden: exceeded quota: labs"


def test_ninth_lab_says_full(monkeypatch):
    monkeypatch.setattr(labs, "RETRY_SECONDS", 0)
    with pytest.raises(LabsFull):
        start(FakeJobs(*[error(403, FULL) for _ in range(3)]))


def test_a_place_that_is_just_being_freed_is_not_called_full(monkeypatch):
    monkeypatch.setattr(labs, "RETRY_SECONDS", 0)
    jobs = FakeJobs(error(403, FULL))
    start(jobs)
    assert jobs.calls == 2


def test_deleting_every_file_does_not_lock_the_student_out():
    box = job_for(ANA, "linux")["spec"]["template"]["spec"]["containers"][0]
    assert "readinessProbe" not in box  # it would keep looking for a file the student may delete
    assert box["startupProbe"]["failureThreshold"] == 30


def test_other_refusals_are_not_called_full():
    with pytest.raises(ApiException):
        start(FakeJobs(error(403, "cannot create resource jobs")))


def test_starting_twice_when_every_place_is_taken_keeps_the_first_lab():
    # Kubernetes checks the quota before the name, so the answer is "quota", not "already exists".
    start(FakeJobs(error(403, FULL)), existing="a lab")
