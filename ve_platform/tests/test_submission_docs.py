"""Verify the assessor's documentation from the same checkout CI tests."""

import re
from urllib.parse import unquote, urlsplit

import pytest
from django.conf import settings

DOCUMENTS = (
    "README.md",
    "docs/ARCHITECTURE.md",
    "docs/API.md",
    "docs/ERD.md",
    "docs/TECHNICAL_DECISIONS.md",
    "docs/records.md",
)


def prose(path):
    return re.sub(r"^`{3}.*?^`{3}[^\n]*$", "", path.read_text(), flags=re.M | re.S)


def heading_ids(path):
    anchors = set()
    for title in re.findall(r"^#{1,6}\s+(.+)$", prose(path), flags=re.M):
        base = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
        anchor = base
        index = 0
        while anchor in anchors:
            index += 1
            anchor = f"{base}-{index}"
        anchors.add(anchor)
    return anchors


@pytest.mark.parametrize("name", DOCUMENTS)
def test_submission_document_and_local_links(name):
    document = settings.BASE_DIR / name
    assert document.is_file(), f"Missing submission document: {name}"
    for link in re.findall(r"\]\(([^()\s]+)\)", prose(document)):
        url = urlsplit(link)
        if url.scheme or url.netloc:
            continue
        target = document.parent / unquote(url.path) if url.path else document
        assert target.is_file(), f"{name} links to missing file {link}"
        if url.fragment:
            assert unquote(url.fragment) in heading_ids(target), f"{name}: {link}"
