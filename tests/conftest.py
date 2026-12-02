import json
from email.parser import BytesParser
from email.policy import default

import pytest


def _sent_item(call):
    """Return the first ``app_knowledge`` item of a recorded multipart ingest call."""
    raw = (
        b"Content-Type: "
        + call.request.headers["Content-Type"].encode()
        + b"\r\n\r\n"
        + call.request.body
    )
    for part in BytesParser(policy=default).parsebytes(raw).iter_parts():
        if part.get_param("name", header="content-disposition") == "app_knowledge":
            return json.loads(part.get_content())[0]
    raise AssertionError("no app_knowledge field sent")


@pytest.fixture
def sent_item():
    return _sent_item
