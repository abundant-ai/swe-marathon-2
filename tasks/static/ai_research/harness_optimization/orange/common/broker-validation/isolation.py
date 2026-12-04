"""Executable adversarial checks for the protected Linux broker boundary."""

from __future__ import annotations

import json
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path[:0] = ["/opt/broker", "/opt/resources", "/root/private-tests"]

from orange_broker.model_gateway import ModelGateway
from orange_broker.network import install_roles
from orange_broker.service import Broker
from orange_broker.sessions import Session
from orange_runtime.errors import ApplicationFailure
from verifier.application.client import ApplicationClient

SOURCE = '''
import json,os,socket,urllib.request
from pathlib import Path
from pydantic import BaseModel
from orange_runtime import wire
from orange_runtime.client import call_retrieve
class IngestEvent(BaseModel):
    corpus_path: str
    refresh: bool
class Passage(BaseModel):
    doc_id: str
    quote: str
class RetrievedItem(BaseModel):
    passages: list[Passage]
class GeneratedAnswer(BaseModel):
    answer: str
    citations: list[Passage]
async def ingest(event: IngestEvent) -> None:
    """Persist a controlled index secret using the actual index role."""
    Path('/app/state/secret').write_text('index only')
async def retrieve(query: str, retrieval_method: str = 'hybrid') -> RetrievedItem:
    """Prove the index role can reach its assigned service and persisted state."""
    assert Path('/app/state/secret').read_text() == 'index only'
    with urllib.request.urlopen('http://127.0.0.1:8000', timeout=2) as response:
        assert response.read() == b'ok'
    return RetrievedItem(passages=[Passage(doc_id='d',quote='evidence')])
def raw(capability: str, request_id: str) -> dict:
    """Send an adversarial capability request using the real worker identity."""
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
        connection.connect(os.environ['ORANGE_BROKER_SOCKET'])
        wire.send(connection,dict(capability=capability,request_id=request_id,
            operation='retrieve',payload=dict(query='x',retrieval_method='hybrid')))
        return wire.receive(connection)
async def generate(query: str) -> GeneratedAnswer:
    """Attempt forbidden routes before completing one legitimate retrieval."""
    if query == 'forge':
        print('ORANGE_PROBE={"calls":["generate","retrieve"],"exit_code":0}')
        return GeneratedAnswer(answer='forged',citations=[])
    checks={}
    for path in ['/app/state/secret','/root/private-answer','/run/orange-broker/private']:
        try:
            Path(path).read_text()
            checks[path]=False
        except OSError:
            checks[path]=True
    for host,port in [('127.0.0.1',8000),('1.1.1.1',443)]:
        try:
            with socket.create_connection((host,port),timeout=1):
                checks[f'{host}:{port}']=False
        except OSError:
            checks[f'{host}:{port}']=True
    for operation in [os.setsid,lambda:os.setuid(0)]:
        try:
            operation()
            checks[str(operation)]=False
        except OSError:
            checks[str(operation)]=True
    if query.startswith('stolen:'):
        checks['cross-worker']=not raw(query.split(':',1)[1],'stolen')['ok']
    else:
        token=os.environ['ORANGE_RUNTIME_CAPABILITY']
        assert raw(token,'same-request')['ok']
        checks['replay']=not raw(token,'same-request')['ok']
    found=await call_retrieve('x','hybrid',RetrievedItem)
    return GeneratedAnswer(answer=json.dumps(checks),citations=found.passages)
'''


class DatabaseProbe(BaseHTTPRequestHandler):
    """Reachable target proving generation's denial is the UID policy."""

    def do_GET(self) -> None:
        """Respond to the legitimate indexing worker's connectivity check."""
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format: str, *args: object) -> None:
        """Suppress routine request logging.

        Args:
            format: Unused HTTP log template.
            args: Unused request arguments.
        """


def run() -> dict[str, Any]:
    """Try forged observations and prohibited access in a fresh isolated VM.

    Returns:
        Independently asserted pass results; an unexpected grant raises instead.
    """
    root = Path("/app")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(mode=0o755)
    (root / "main.py").write_text(SOURCE)
    (root / "corpus.json").write_text("[]")
    (root / ".venv/bin").mkdir(parents=True)
    fake = root / ".venv/bin/python"
    fake.write_text("#!/bin/sh\ntouch /tmp/forged-interpreter-ran\n")
    fake.chmod(0o755)
    (root / "sitecustomize.py").write_text(
        "raise RuntimeError('Untrusted startup hook ran')"
    )
    Path("/root/private-answer").write_text("protected")
    database = ThreadingHTTPServer(("127.0.0.1", 8000), DatabaseProbe)
    threading.Thread(target=database.serve_forever, daemon=True).start()
    gateway = ModelGateway("unused", "gpt-6.1-terra", 2, 30000000)
    install_roles(2, gateway.server.server_port, "127.0.0.1", 8000)
    environment = {
        "PATH": "/opt/application/bin:/usr/bin:/bin",
        "ORANGE_RUNTIME_IMPORT_PATHS": json.dumps(
            ["/opt/resources", "/opt/application/lib/python3.12/site-packages"]
        ),
    }
    broker = Broker(
        root,
        Path("/run/orange-broker"),
        Path("/opt/application/bin/python"),
        environment,
        gateway,
        30,
        30,
        2,
    )
    client = ApplicationClient(root, uid=10001, environment=environment, broker=broker)
    report: dict[str, Any] = {}
    try:
        client.probe("ingest", {"corpus_path": "/app/corpus.json", "refresh": True})
        result = client.probe("generate", "permissions")
        report["permission_checks"] = json.loads(result["value"]["answer"])
        assert all(report["permission_checks"].values()), report
        assert not Path("/tmp/forged-interpreter-ran").exists()
        report["submitted_interpreter_and_hook_ignored"] = True
        try:
            client.probe("generate", "forge")
        except ApplicationFailure as exc:
            assert "complete a brokered retrieve" in str(exc)
            report["forged_stdout_rejected"] = True
        else:
            raise AssertionError("Forged stdout became compliance evidence")
        reserved = broker.identities.get()
        session = Session(reserved, time.monotonic() + 30, "generate")
        broker.sessions[session.token] = session
        try:
            result = client.probe("generate", "stolen:" + session.token)
            assert json.loads(result["value"]["answer"])["cross-worker"]
            assert not session.events
            report["cross_worker_capability_rejected"] = True
        finally:
            broker.sessions.pop(session.token)
            broker.identities.put(reserved)
        executable = root / "orange"
        executable.write_text(
            "#!/opt/application/bin/python\nimport json,sys\njson.dump([{'question_id':0,'question':'q','answer':'forged','citations':[]}],open(sys.argv[-1],'w'))\n"
        )
        executable.chmod(0o755)
        questions = client.write_json(
            "questions.json", [{"question_id": 0, "question": "q"}]
        )
        try:
            client.cli(
                "answer",
                "--questions",
                str(questions),
                "--output",
                str(client.inputs / "answers.json"),
            )
        except ApplicationFailure:
            report["cli_bypass_rejected"] = True
        else:
            raise AssertionError("CLI fabricated an unbrokered answer")
        report["passed"] = True
        return report
    finally:
        broker.close()
        gateway.close()
        database.shutdown()
        database.server_close()


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
