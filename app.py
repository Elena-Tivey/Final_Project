"""Book Catalogue - a small Flask app that tracks the books a user owns.
 
      python app.py
Then open http://127.0.0.1:5000
"""
import os
import re
import sqlite3
from functools import wraps

import requests
from flask import (Flask, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-me-in-production")
DATABASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "books.db")
SEED_USERS = [("user1", "password1"), ("user2", "password2")]
GOOGLE_BOOKS_URL = "https://www.googleapis.com/books/v1/volumes"
OPEN_LIBRARY_URL = "https://openlibrary.org/search.json"
# Paste your own key here, or set the GOOGLE_BOOKS_API_KEY environment variable.
# Without a key, requests share Google's anonymous quota, which is often used up.
GOOGLE_BOOKS_API_KEY = os.environ.get("GOOGLE_BOOKS_API_KEY", "")


# ----------------------------- database -----------------------------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db

@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()

def init_db():
    db = sqlite3.connect(DATABASE)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            username      TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL
        );
        """
    )

    # Creating a new books table each time the app is run is acceptable.
    cols = [r[1] for r in db.execute("PRAGMA table_info(books)")]
    if cols and "thumbnail_url" not in cols:
        db.execute("DROP TABLE books")
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS books (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            volume_id      TEXT NOT NULL,
            isbn           TEXT NOT NULL,
            title          TEXT NOT NULL,
            author         TEXT NOT NULL,
            page_count     INTEGER,
            average_rating REAL,
            thumbnail_url  TEXT,
            UNIQUE (user_id, isbn)
        )
        """
    )
    # No registration page: seed a few accounts on first run.
    if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        for name, pw in SEED_USERS:
            db.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (name, generate_password_hash(pw)),
            )
    db.commit()
    db.close()


# ----------------------------- auth -----------------------------
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("user_id") is None:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Please enter your username and password.", "error")
            return render_template("login.html")

        user = get_db().execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Incorrect username or password.", "error")
        else:
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            return redirect(url_for("index"))
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ----------------------------- Google API -----------------------------
class BookLookupError(Exception):
    """Raised with a user-friendly message when a lookup fails."""

class GoogleUnavailable(BookLookupError):
    """Google Books can't be used right now (quota, permission or network)."""

def normalise_isbn(raw):
    isbn = re.sub(r"[\s-]", "", raw or "")
    if not re.fullmatch(r"\d{9}[\dXx]|\d{13}", isbn):
        raise BookLookupError(
            "Enter a valid ISBN: 10 or 13 characters, digits only (hyphens are fine)."
        )
    return isbn.upper()

def google_get(url, params=None):
    """GET a Google Books URL and return parsed JSON, or raise BookLookupError."""
    params = dict(params or {})
    if GOOGLE_BOOKS_API_KEY:
        params["key"] = GOOGLE_BOOKS_API_KEY
    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
    except requests.exceptions.RequestException as exc:
        print("Google Books error:", exc)
        raise GoogleUnavailable(
            "Could not reach the Google Books service. Try again in a moment."
        )
    try:
        data = resp.json()
    except ValueError:
        raise BookLookupError("Google Books returned a response we could not read.")
    if not isinstance(data, dict):
        raise BookLookupError("Google Books returned data in an unexpected format.")
    return data

def parse_volume(item):
    """Turn one Google Books volume into the fields we store.

    Raises KeyError/TypeError/AttributeError if required fields are missing.
    """
    info = item["volumeInfo"]
    isbn = None
    for ident in info.get("industryIdentifiers") or []:
        if ident.get("type") == "ISBN_13":
            isbn = ident.get("identifier")
            break
        if ident.get("type") == "ISBN_10" and isbn is None:
            isbn = ident.get("identifier")
    thumb = (info.get("imageLinks") or {}).get("thumbnail")
    if thumb:
        thumb = thumb.replace("http://", "https://", 1)
    return {
        "volume_id": item["id"],
        "isbn": isbn,
        "title": info["title"],
        "author": ", ".join(info.get("authors") or ["Unknown author"]),
        "page_count": info.get("pageCount"),
        "average_rating": info.get("averageRating"),
        "thumbnail_url": thumb,
    }

def search_books(search_type, query):
    """Search Google Books by ISBN or title; return a list of parsed volumes."""
    if search_type == "isbn":
        q = "isbn:" + normalise_isbn(query)
    else:
        query = (query or "").strip()
        if not query:
            raise BookLookupError("Enter a title to search for.")
        q = "intitle:" + query
    try:
        data = google_get(GOOGLE_BOOKS_URL,
                          {"q": q, "maxResults": 10, "printType": "books"})
    except GoogleUnavailable:
        print("Falling back to Open Library")
        # Google is blocked or out of quota: use Open Library instead.
        return search_open_library(search_type, query)
    results = []
    for item in data.get("items") or []:
        try:
            results.append(parse_volume(item))
        except (KeyError, TypeError, AttributeError):
            continue  # skip malformed entries
    if not results:
        if data.get("items"):
            raise BookLookupError("Google Books returned data in an unexpected format.")
        raise BookLookupError("No books found for that search.")
    return results

def search_open_library(search_type, query):
    """Fallback search using Open Library (free, no API key needed)."""
    params = {
        "limit": 10,
        "fields": "key,title,author_name,number_of_pages_median,cover_i,"
                  "isbn,ratings_average",
    }
    if search_type == "isbn":
        params["q"] = "isbn:" + normalise_isbn(query)
    else:
        params["title"] = query.strip()
    try:
        resp = requests.get(OPEN_LIBRARY_URL, params=params, timeout=10,
                            headers={"User-Agent": "BookCatalogueCourseProject"})
        resp.raise_for_status()
        data = resp.json()
    except (requests.exceptions.RequestException, ValueError) as exc:
        print("Open Library error:", exc)
        raise BookLookupError(
            "Could not reach the book search services. Check your internet "
            "connection and try again."
        )
    results = []
    try:
        for doc in data.get("docs") or []:
            key = doc.get("key", "")
            if not key or not doc.get("title"):
                continue
            rating = doc.get("ratings_average")
            cover = doc.get("cover_i")
            results.append({
                "volume_id": "ol:" + key.split("/")[-1],
                "isbn": (doc.get("isbn") or [None])[0],
                "title": doc["title"],
                "author": ", ".join(doc.get("author_name") or ["Unknown author"]),
                "page_count": doc.get("number_of_pages_median"),
                "average_rating": round(rating, 1) if rating else None,
                "thumbnail_url": (f"https://covers.openlibrary.org/b/id/{cover}-M.jpg"
                                  if cover else None),
            })
    except (AttributeError, TypeError):
        raise BookLookupError("The book search returned data in an unexpected format.")
    if not results:
        raise BookLookupError("No books found for that search.")
    return results

def book_from_form(form):
    """Rebuild a book from the hidden fields of a chosen search result."""
    def num(name, kind):
        try:
            return kind(form.get(name)) if form.get(name) else None
        except ValueError:
            return None
    title = (form.get("title") or "").strip()
    if not title:
        raise BookLookupError("That book could not be identified.")
    return {
        "volume_id": form["volume_id"],
        "isbn": form.get("isbn") or None,
        "title": title,
        "author": form.get("author") or "Unknown author",
        "page_count": num("page_count", int),
        "average_rating": num("average_rating", float),
        "thumbnail_url": form.get("thumbnail_url") or None,
    }


def save_book(book):
    db = get_db()
    db.execute(
        """INSERT INTO books (user_id, volume_id, isbn, title, author,
                              page_count, average_rating, thumbnail_url)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (session["user_id"], book["volume_id"], book["isbn"], book["title"],
         book["author"], book["page_count"], book["average_rating"],
         book["thumbnail_url"]),
    )
    db.commit()


# -------------------------------- routes --------------------------------
@app.route("/")
@login_required
def index():
    books = get_db().execute(
        "SELECT * FROM books WHERE user_id = ? ORDER BY title COLLATE NOCASE",
        (session["user_id"],),
    ).fetchall()
    return render_template("index.html", books=books)


@app.route("/search", methods=["POST"])
@login_required
def search():
    search_type = request.form.get("search_type", "isbn")
    if search_type not in ("isbn", "title"):
        search_type = "isbn"
    query = request.form.get("query", "")
    try:
        results = search_books(search_type, query)
        # An ISBN search with exactly one hit needs no choosing: add it.
        if search_type == "isbn" and len(results) == 1:
            save_book(results[0])
            flash(f"Book \u201c{results[0]['title']}\u201d added.", "ok")
            return redirect(url_for("index"))
    except BookLookupError as exc:
        print(f"SEARCH FAILED ({type(exc).__name__}): {exc}")
        flash(str(exc), "error")
        return redirect(url_for("index"))
    except sqlite3.IntegrityError:
        flash("That book is already in your catalogue.", "error")
        return redirect(url_for("index"))
    print(f"SEARCH OK: {len(results)} result(s) for {search_type}={query!r}")

    owned = {r["volume_id"] for r in get_db().execute(
        "SELECT volume_id FROM books WHERE user_id = ?", (session["user_id"],))}
    return render_template("results.html", results=results, owned=owned,
                           query=query, search_type=search_type)

@app.route("/add", methods=["POST"])
@login_required
def add_book():
    volume_id = request.form.get("volume_id", "")
    if not re.fullmatch(r"(ol:)?[A-Za-z0-9_-]+", volume_id):
        flash("That book could not be identified.", "error")
        return redirect(url_for("index"))
    try:
        # The chosen result's details come from the results page, so no second
        # request to Google is needed.
        book = book_from_form(request.form)
        save_book(book)
        flash(f"Book \u201c{book['title']}\u201d added.", "ok")
    except BookLookupError as exc:
        flash(str(exc), "error")
    except sqlite3.IntegrityError:
        flash("That book is already in your catalogue.", "error")
    return redirect(url_for("index"))

@app.route("/delete/<int:book_id>", methods=["POST"])
@login_required
def delete_book(book_id):
    db = get_db()

    # Read the title first, before the row is deleted
    book = db.execute(
        "SELECT title FROM books WHERE id = ? AND user_id = ?",
        (book_id, session["user_id"]),
    ).fetchone()

    cur = db.execute(
        "DELETE FROM books WHERE id = ? AND user_id = ?",
        (book_id, session["user_id"]),
    )
    db.commit()

    if cur.rowcount and book:
        flash(f"Book “{book['title']}” removed.", "ok")
    else:
        flash("That book was not found.", "error")
    return redirect(url_for("index"))

init_db()

if __name__ == "__main__":
    app.run(debug=True)
