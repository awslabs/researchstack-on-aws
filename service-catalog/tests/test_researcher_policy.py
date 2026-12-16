# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Guards for examples/researcher-policy.json and the template buckets it relies on.

Reads stay broad (public and collaborator datasets). Every action that writes,
deletes, starts, stops or opens a session must carry a Condition, and the S3 write
condition only works on buckets that have ABAC enabled (ADR 0023).
"""
import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
POLICY = json.loads((REPO / "examples" / "researcher-policy.json").read_text(encoding="utf-8"))

# Actions that change or reach into resources. Each must be conditioned.
SCOPED_ACTIONS = {
    "s3:PutObject", "s3:DeleteObject", "s3:RestoreObject",
    "ec2:StartInstances", "ec2:StopInstances",
    "ssm:StartSession", "ssm:TerminateSession", "ssm:ResumeSession",
}


SHELL_DOCUMENT = "arn:aws:ssm:*:*:document/SSM-SessionManagerRunShell"


def _actions(stmt):
    a = stmt["Action"]
    return [a] if isinstance(a, str) else a


def _allow_statements():
    return [s for s in POLICY["Statement"] if s["Effect"] == "Allow"]


def test_scoped_actions_are_never_granted_unconditionally_on_all_resources():
    for stmt in _allow_statements():
        hit = SCOPED_ACTIONS & set(_actions(stmt))
        if hit:
            assert stmt["Resource"] != "*", f"{stmt['Sid']}: {sorted(hit)} on '*'"


def test_tag_conditioned_statements_require_managed_by_research_stack():
    expected = {
        "s3:PutObject": ("aws:ResourceTag/ManagedBy", "ResearchStack"),
        "ec2:StartInstances": ("aws:ResourceTag/ManagedBy", "ResearchStack"),
        "ssm:StartSession": ("ssm:resourceTag/ManagedBy", "ResearchStack"),
    }
    seen = set()
    for stmt in _allow_statements():
        # StartSession also needs the (untaggable) default shell document; that one
        # statement targets only the document ARN and has nothing to condition on.
        if stmt["Resource"] == SHELL_DOCUMENT:
            continue
        for action, (key, value) in expected.items():
            if action in _actions(stmt):
                assert stmt["Condition"]["StringEquals"][key] == value, stmt["Sid"]
                seen.add(action)
    assert seen == set(expected), f"missing conditioned statements for {set(expected) - seen}"


def test_session_end_and_resume_limited_to_the_callers_own_sessions():
    # Session resources carry no ManagedBy tag; AWS's documented pattern is the
    # session-id tag, which Session Manager sets to the caller's aws:userid.
    for stmt in _allow_statements():
        if {"ssm:TerminateSession", "ssm:ResumeSession"} & set(_actions(stmt)):
            cond = stmt["Condition"]["StringEquals"]
            assert cond == {"ssm:resourceTag/aws:ssmmessages:session-id": "${aws:userid}"}


def test_s3_reads_stay_broad_so_public_and_collaborator_datasets_work():
    reads = [s for s in _allow_statements() if "s3:GetObject" in _actions(s)]
    assert len(reads) == 1 and reads[0]["Resource"] == "*" and "Condition" not in reads[0]
    assert "s3:PutObject" not in _actions(reads[0]) and "s3:DeleteObject" not in _actions(reads[0])


# --- Templates: ABAC must be on for the buckets researchers write to, off for the
# --- ParallelCluster bootstrap bucket (it holds scripts nodes run as root).

def _bucket_block(template, logical_id):
    text = (REPO / "templates" / template).read_text(encoding="utf-8")
    start = text.index(f"\n  {logical_id}:\n    Type: AWS::S3::Bucket")
    nxt = re.search(r"\n  [A-Za-z0-9]+:\n    Type:", text[start + 1:])
    return text[start: start + 1 + nxt.start()] if nxt else text[start:]


@pytest.mark.parametrize("template,logical_id", [
    ("storage/s3-research-bucket.yaml", "S3Bucket"),
    ("storage/s3-files.yaml", "S3Bucket"),
    ("ml/sagemaker-studio.yaml", "ResearchDataBucket"),
])
def test_researcher_writable_buckets_enable_abac_and_carry_the_tag(template, logical_id):
    block = _bucket_block(template, logical_id)
    assert re.search(r"^\s+AbacStatus: Enabled\s*$", block, re.M), template
    assert "Key: ManagedBy" in block and "Value: ResearchStack" in block, template


def test_parallelcluster_bootstrap_bucket_does_not_enable_abac():
    block = _bucket_block("compute/parallelcluster-hpc.yaml", "BootstrapBucket")
    assert not re.search(r"^\s+AbacStatus: Enabled\s*$", block, re.M)
