import json
from email.parser import BytesParser
from email.policy import default

import pytest


def _sent_item(request):
    """Return the first ``app_knowledge`` item of a recorded multipart ingest request."""
    raw = (
        b"Content-Type: "
        + request.headers["Content-Type"].encode()
        + b"\r\n\r\n"
        + request.get_data()
    )
    for part in BytesParser(policy=default).parsebytes(raw).iter_parts():
        if part.get_param("name", header="content-disposition") == "app_knowledge":
            return json.loads(part.get_content())[0]
    raise AssertionError("no app_knowledge field sent")


@pytest.fixture
def sent_item():
    return _sent_item
