"""The MCP server: protocol framing, safe command allow-list, validated task answers."""
import io
import json

import pytest

from agents import core, mcp_server, schemas


def call(name, **arguments):
    reply = mcp_server.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                               "params": {"name": name, "arguments": arguments}})
    result = reply["result"]
    return result["isError"], result["content"][0]["text"]


def test_protocol_handshake_and_tool_list(env):
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 3, "method": "nope"}]
    out = io.StringIO()
    mcp_server.serve(io.StringIO("\n".join(map(json.dumps, lines)) + "\nnot json\n"), out)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [r.get("id") for r in replies] == [1, 2, 3, None]        # no reply to the notification
    assert replies[0]["result"]["protocolVersion"] == "2024-11-05"
    names = {t["name"] for t in replies[1]["result"]["tools"]}
    assert {"jobs", "job", "answer_task", "run"} <= names
    assert replies[2]["error"]["code"] == -32601 and replies[3]["error"]["code"] == -32700


def test_irreversible_commands_and_odd_arguments_are_refused(env):
    for command, args in (("mark-applied", ["abc123"]), ("outcome", []), ("approve", []), ("sheet", []),
                          ("packet", ["abc123", "--skip-review"]), ("packet", ["abc123", "--rm"]), ("packet", ["../../etc"]), ("ingest", ["file:///x"])):
        error, text = call("run", command=command, args=args)
        assert error and "not" in text


def test_job_listing_and_detail(job):
    error, text = call("jobs")
    assert not error and json.loads(text)[0]["id"] == job["id"]
    error, text = call("job", job_id=job["id"])
    detail = json.loads(text)
    assert not error and detail["requirements"]["must_have"] == ["ROS 2"] and "ITAR" in detail["description"]
    assert call("job", job_id="../x")[0]


def test_answer_task_validates_and_never_overwrites_silently(env, monkeypatch):
    monkeypatch.setattr(core, "is_manual", lambda: True)
    with pytest.raises(core.ManualTaskPending) as pending:
        core.llm_json("fit", "system", "input", schemas.BlindVerdict)
    key = pending.value.key
    assert [t["key"] for t in json.loads(call("pending_tasks")[1])] == [key]
    assert "## Schema (BlindVerdict)" in call("read_task", key=key)[1]
    error, text = call("answer_task", key=key, answer={"wrong": 1})
    assert error and "does not match BlindVerdict" in text
    sample = {"winner": "A", "reason": "cites the measured result"}
    assert not call("answer_task", key=key, answer=sample)[0]
    assert call("answer_task", key=key, answer=sample)[0]                  # exists: refused
    assert not call("answer_task", key=key, answer=sample, replace=True)[0]
    assert call("pending_tasks")[1] == "[]"
    assert call("read_task", key="../../secrets")[0]


def test_add_job_needs_a_real_description(env, monkeypatch):
    monkeypatch.setattr(core, "is_manual", lambda: True)
    assert call("add_job", company="Acme", title="Perception Engineer", description="short")[0]
    error, text = call("add_job", company="Acme", title="Perception Engineer",
                       description="Build perception for robots. " * 20)
    assert not error and json.loads(text)["job_id"]


def test_client_config_points_at_this_checkout():
    server = mcp_server.client_config()["mcpServers"]["jobbot"]
    assert server["args"][-1] == "mcp" and server["args"][0].endswith("jobbot.py")


def test_postings_to_add_and_add_job_guards(env):
    from agents import simplify
    simplify.write_queue([{"company": "Acme", "title": "Perception Engineer", "location": "Boston, MA",
                           "url": "https://acme.wd5.myworkdayjobs.com/Ext/job/Boston/P_R1", "posted_at": None,
                           "sponsorship": ""}])
    err, text = call("postings_to_add")
    assert not err and "myworkdayjobs" in text
    err, text = call("add_job", company="Acme", title="Perception Engineer",
                     description="Checking your browser before accessing. Verify you are human. " * 5)
    assert err and "bot check" in text
    err, text = call("add_job", company="Acme", title="Perception Engineer", url="javascript:alert(1)",
                     description="Build SLAM systems for mobile robots. " * 10)
    assert err and "https" in text
    err, text = call("add_job", company="Acme", title="Perception Engineer", location="Boston, MA",
                     url="https://acme.wd5.myworkdayjobs.com/Ext/job/Boston/P_R1",
                     description="Build SLAM systems for mobile robots. " * 10)
    assert not err and json.loads(text)["job_id"]
    assert json.loads(call("postings_to_add")[1]) == []           # added postings leave the queue
    simplify.write_queue([])
    assert not simplify.queue_paths()[1].exists()
