# Book Catalogue

A small Flask web app for keeping track of the books you own. Search by ISBN or
title using the Google Books API, pick the right edition, and save it with its
cover, author, page count and average rating.

## Run it

```
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:5000 in a web browser.

The database (`books.db`) is created automatically on first run.

## Log in

| Username | Password  |
|----------|-----------|
| user1    | password1 |
| user2    | password2 |

Each user has their own separate list of books. Accounts come from the
`SEED_USERS` list near the top of `app.py` and are stored in the `users` table.

## Using it

- Choose **ISBN** or **Title**, type your search, and click **Search**.
- An ISBN search with a single match is added straight away. Otherwise a list of
  results is shown; click **Add** on the one you own.
- Search results are limited to 10 per search by design, to keep the list short
  and easy to scan. If your book isn't listed, try a more specific title or
  search by ISBN.
- Click **Delete** on a book to remove it from your list. You'll be asked to
  confirm first.

## Notes on the Google Books API

The app works without an API key. Google limits anonymous requests, so if its
quota is used up or access is denied, the app automatically falls back to Open
Library (https://openlibrary.org) so searches keep working. Ratings may show
"n/a" for books found that way.

To use your own Google key, set it as an environment variable before starting:

```
export GOOGLE_BOOKS_API_KEY="your-key"      # Mac/Linux
$env:GOOGLE_BOOKS_API_KEY="your-key"        # Windows PowerShell
```
