# What Open Library and Audnexus list for an author and a series

Research for issue #243 (slice 10, series and follows, spec #69 section 4.11). Facts only, checked live on 2026-12-26 with a
plain GET and a User-Agent that names no household. The titles quoted are from the public answers.

## Open Library

- **Finding the author.** `GET /search/authors.json?q=james+corey` answers 14 authors. Several people share the name
  (Elias James Corey the chemist, James Corey Goode, "James S. A. Corey" with 92 works). Each has a key (`OL6982995A`), a
  `work_count` and a `top_work`. So an author follow must be a pick among candidates, never a silent name match.
- **Listing an author's works.** `GET /search.json?q=author_key:OL6982995A&fields=key,title,author_name,first_publish_year,series_key,series_name,series_position,edition_count&limit=100`
  answers 113 works for that one author, 100 to a request. The list is not a bibliography: it holds translations
  ("Guerra de Calibán / Caliban's War", "Despertar Del Leviatán / Leviathan Wakes"), signed-copy and carton listings
  ("Mercy of Gods - Carton of 10 Signed Copies"), sets ("Expanse Series, Collection Set of 3 Books"), several works for
  one book, and a few with a co-author or translator in `author_name`. Most carry no series tag. It gives a first
  publication **year**, never a date.
- **Listing a series.** `q=series_key:OL334747L` answers exactly the series' works with their place (#228). That list is
  clean and complete for the series Open Library has curated (The Expanse: 9, Dune: 6); novellas and omnibuses are
  untagged.
- The Solr schema behind `search.json` is documented as not guaranteed stable.

## Audnexus

- `GET /authors?name=James%20S.%20A.%20Corey` answers a list in which the same author ASIN (`B004AQ1W8Y`) repeats many
  times.
- `GET /authors/{asin}` answers a name, a description, genres and an image. It has **no list of the author's works**.
- So Audnexus cannot drive an author follow or a series follow. It stays what it is for the library: an audiobook's record by
  ASIN.

## What follows can and cannot do (the decision this research supports)

- A **series follow** is reliable: the list is the series, with positions.
- An **author follow** is a suggestion list. It filters to the author's own works (the author is named in `author_name`
  and is not only a co-author), in the household language, and drops collections (the rule of the Add page), titles with
  a "/" (translations), the same book twice (same main title and author), and signed or carton listings. What is
  dropped is kept with the reason, shown, and never wanted by itself. Everything it keeps is a **suggestion**: a person
  accepts or dismisses it, and a dismissal sticks.
- Because Open Library gives only a year, a follow cannot want "entries released after it began" by date. It remembers
  the list as it stood when the follow was made (the **back catalogue**, wanted only through an explicit backfill) and
  treats an entry that appears in a later sync as **new**.
- Hardcover (needs a token, beta schema) remains the better source for dates and for audiobooks; it is not needed for any
  of this and is not built.
