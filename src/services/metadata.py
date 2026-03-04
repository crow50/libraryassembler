"""Metadata fetching service for LibraryAssembler."""
from __future__ import annotations

import logging
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)


class MetadataService:
    """Service to fetch book metadata from multiple providers."""

    OPENLIBRARY_URL = "https://openlibrary.org/api/books?bibkeys=ISBN:{isbn}&format=json&jscmd=data"
    GOOGLEBOOKS_URL = "https://www.googleapis.com/books/v1/volumes?q=isbn:{isbn}"

    def fetch_by_isbn(self, isbn: str) -> Optional[dict[str, Any]]:
        """Fetch metadata by ISBN, trying OpenLibrary then Google Books."""
        isbn = isbn.strip().replace("-", "")
        
        # Try OpenLibrary first
        metadata = self._fetch_from_openlibrary(isbn)
        if metadata:
            logger.info(f"Metadata for {isbn} found on OpenLibrary")
            return metadata
            
        # Fallback to Google Books
        metadata = self._fetch_from_googlebooks(isbn)
        if metadata:
            logger.info(f"Metadata for {isbn} found on Google Books")
            return metadata
            
        logger.warning(f"No metadata found for ISBN: {isbn}")
        return None

    def _fetch_from_openlibrary(self, isbn: str) -> Optional[dict[str, Any]]:
        """Fetch from OpenLibrary API."""
        try:
            url = self.OPENLIBRARY_URL.format(isbn=isbn)
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()
            
            key = f"ISBN:{isbn}"
            if key not in data:
                return None
                
            book_data = data[key]
            
            # Extract authors
            authors = [a.get("name") for a in book_data.get("authors", []) if a.get("name")]
            author = ", ".join(authors) if authors else "Unknown"
            
            # Extract cover
            cover_url = None
            if "cover" in book_data:
                cover_url = book_data["cover"].get("large") or book_data["cover"].get("medium") or book_data["cover"].get("small")
            
            return {
                "isbn": isbn,
                "title": book_data.get("title"),
                "author": author,
                "publisher": book_data.get("publishers", [{"name": None}])[0].get("name"),
                "published_date": book_data.get("publish_date"),
                "description": book_data.get("notes"), # OpenLibrary 'data' cmd often has notes instead of full description
                "cover_url": cover_url,
                "source": "OpenLibrary"
            }
        except Exception as e:
            logger.error(f"Error fetching from OpenLibrary: {e}")
            return None

    def _fetch_from_googlebooks(self, isbn: str) -> Optional[dict[str, Any]]:
        """Fetch from Google Books API."""
        try:
            url = self.GOOGLEBOOKS_URL.format(isbn=isbn)
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()
            
            if data.get("totalItems", 0) == 0:
                return None
                
            volume_info = data["items"][0]["volumeInfo"]
            
            # Extract authors
            authors = volume_info.get("authors", [])
            author = ", ".join(authors) if authors else "Unknown"
            
            # Extract cover
            image_links = volume_info.get("imageLinks", {})
            cover_url = image_links.get("extraLarge") or image_links.get("large") or image_links.get("medium") or image_links.get("small") or image_links.get("thumbnail")
            
            return {
                "isbn": isbn,
                "title": volume_info.get("title"),
                "author": author,
                "publisher": volume_info.get("publisher"),
                "published_date": volume_info.get("publishedDate"),
                "description": volume_info.get("description"),
                "cover_url": cover_url,
                "source": "Google Books"
            }
        except Exception as e:
            logger.error(f"Error fetching from Google Books: {e}")
            return None
