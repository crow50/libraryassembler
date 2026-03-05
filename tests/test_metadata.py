from __future__ import annotations

from unittest.mock import Mock

from services.metadata import MetadataService


def test_fetch_from_openlibrary_parses_response(monkeypatch):
    isbn = "9780140328721"
    payload = {
        f"ISBN:{isbn}": {
            "title": "Matilda",
            "publish_date": "October 1, 1988",
            "publishers": [{"name": "Puffin"}],
            "cover": {"large": "https://covers.openlibrary.org/b/id/12345-L.jpg"},
            "notes": "A story about a brilliant girl.",
            "authors": [{"name": "Roald Dahl"}]
        }
    }

    mock_response = Mock()
    mock_response.json.return_value = payload
    mock_response.status_code = 200
    mock_response.raise_for_status = Mock()

    def mock_get(url, timeout):
        assert f"ISBN:{isbn}" in url
        return mock_response

    monkeypatch.setattr("services.metadata.requests.get", mock_get)

    service = MetadataService()
    result = service._fetch_from_openlibrary(isbn)

    assert result == {
        "isbn": isbn,
        "title": "Matilda",
        "description": "A story about a brilliant girl.",
        "published_date": "October 1, 1988",
        "publisher": "Puffin",
        "author": "Roald Dahl",
        "cover_url": "https://covers.openlibrary.org/b/id/12345-L.jpg",
        "source": "OpenLibrary"
    }


def test_fetch_from_googlebooks_parses_response(monkeypatch):
    isbn = "9780140328721"
    payload = {
        "totalItems": 1,
        "items": [{
            "volumeInfo": {
                "title": "Matilda",
                "publishedDate": "1988",
                "publisher": "Puffin",
                "imageLinks": {"thumbnail": "http://books.google.com/thumbnail"},
                "description": "A story about a brilliant girl.",
                "authors": ["Roald Dahl"]
            }
        }]
    }

    mock_response = Mock()
    mock_response.json.return_value = payload
    mock_response.status_code = 200
    mock_response.raise_for_status = Mock()

    monkeypatch.setattr("services.metadata.requests.get", lambda url, timeout: mock_response)

    service = MetadataService()
    result = service._fetch_from_googlebooks(isbn)

    assert result == {
        "isbn": isbn,
        "title": "Matilda",
        "description": "A story about a brilliant girl.",
        "published_date": "1988",
        "publisher": "Puffin",
        "author": "Roald Dahl",
        "cover_url": "http://books.google.com/thumbnail",
        "source": "Google Books"
    }


def test_fetch_by_isbn_tries_multiple_sources(monkeypatch):
    isbn = "9780140328721"

    service = MetadataService()

    # Test OpenLibrary first
    mock_ol = Mock(return_value={"title": "OL Title", "source": "OpenLibrary"})
    monkeypatch.setattr(service, "_fetch_from_openlibrary", mock_ol)

    result = service.fetch_by_isbn(isbn)
    assert result["source"] == "OpenLibrary"

    # Test fallback to Google Books
    monkeypatch.setattr(service, "_fetch_from_openlibrary", lambda x: None)
    mock_gb = Mock(return_value={"title": "GB Title", "source": "Google Books"})
    monkeypatch.setattr(service, "_fetch_from_googlebooks", mock_gb)

    result = service.fetch_by_isbn(isbn)
    assert result["source"] == "Google Books"


def test_fetch_from_openlibrary_handles_missing_authors_and_publishers(monkeypatch):
    isbn = "9780000000000"
    payload = {
        f"ISBN:{isbn}": {
            "title": "Minimal Book",
        }
    }

    mock_response = Mock()
    mock_response.json.return_value = payload
    mock_response.status_code = 200
    mock_response.raise_for_status = Mock()

    monkeypatch.setattr("services.metadata.requests.get", lambda url, timeout: mock_response)

    service = MetadataService()
    result = service._fetch_from_openlibrary(isbn)

    assert result["author"] is None
    assert result["publisher"] is None


def test_fetch_from_googlebooks_handles_missing_authors(monkeypatch):
    isbn = "9780000000000"
    payload = {
        "totalItems": 1,
        "items": [{
            "volumeInfo": {
                "title": "Minimal Book",
            }
        }]
    }

    mock_response = Mock()
    mock_response.json.return_value = payload
    mock_response.status_code = 200
    mock_response.raise_for_status = Mock()

    monkeypatch.setattr("services.metadata.requests.get", lambda url, timeout: mock_response)

    service = MetadataService()
    result = service._fetch_from_googlebooks(isbn)

    assert result["author"] is None
