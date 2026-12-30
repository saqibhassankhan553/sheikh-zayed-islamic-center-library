"""Library Management System - web app on Oracle (Flask + python-oracledb).

Issue, return and renew always go through PKG_LIBRARY, so every rule
(book limit, active membership, copy availability, fine) stays in the database.
"""
import configparser
import csv
import hashlib
import http.cookiejar
import io
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import urllib.request
import time
import urllib.parse
import webbrowser
from datetime import date, datetime, time as clock, timedelta
from pathlib import Path

import oracledb
from flask import (Flask, Response, abort, flash, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config.ini"
WEB_PORT = 5000

# The name shown on every page. Change it here only.
CENTRE = "Sheikh Zayed Islamic Centre"
CENTRE_URDU = "شیخ زاید اسلامک سینٹر لائبریری"

# Shown in small letters at the end of every page.
MAKER = "Saqib Hassan Khan"
MAKER_PHONE = "saqibhassankhan553@gmail.com"

# Reader screen: while a PIN is set, this computer shows only the books.
READER = {"pin": None}

# Backgrounds the librarian can choose from. The choice is kept in config.ini.
LOOKS = {"day": "Daylight", "evening": "Evening hall", "clean": "Clean and simple"}
LOOK = {"name": "day"}

# The official logo, once the librarian has added it. Until then a simple SZIC mark is drawn.
LOGO_TYPES = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg", b"RIFF": "webp"}


def logo_file():
    return next((p for p in sorted((BASE / "static").glob("logo.*")) if p.suffix[1:] in LOGO_TYPES.values()), None)
READER_PAGES = ("reader", "reader_end", "subject", "find", "static")
PER_PAGE = 48          # books shown on one page of a bookcase

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
pool = None
RULES = {"max_books": 3, "issue_days": 14, "fine_per_day": 10}


# ---------- database helpers ----------

def rows(sql, **params):
    """Run a SELECT and return a list of dictionaries."""
    with pool.acquire() as con, con.cursor() as cur:
        cur.execute(sql, params)
        names = [c[0].lower() for c in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]


def call(proc, args):
    """Run a PKG_LIBRARY procedure and save the change."""
    with pool.acquire() as con, con.cursor() as cur:
        cur.callproc("pkg_library." + proc, args)
        con.commit()


def load_rules():
    """Read the limits from the package, so they are defined in one place."""
    with pool.acquire() as con, con.cursor() as cur:
        for key in RULES:
            var = cur.var(oracledb.NUMBER)
            cur.execute("BEGIN :v := pkg_library.c_%s; END;" % key, {"v": var})
            RULES[key] = int(var.getvalue())


def friendly(err):
    text = str(err)
    own = re.search(r"ORA-20\d{3}: (.+)", text)
    if own:
        return own.group(1).strip()
    if "ORA-00001" in text:
        return "This record already exists (duplicate value). " + text.splitlines()[0]
    return text.splitlines()[0]


# ---------- data ----------
# A library can hold many thousands of books, so every list asks Oracle for
# one page at a time instead of loading everything.

ORDER = "UPPER(LTRIM(b.title)), b.book_id"
PAGE = " OFFSET :skip ROWS FETCH NEXT :take ROWS ONLY"
BOOK_FROM = """
    FROM book b
    LEFT JOIN author a ON a.author_id = b.author_id
    LEFT JOIN section s ON s.section_id = b.section_id
    LEFT JOIN category c ON c.category_id = s.category_id """
COPIES = """
    LEFT JOIN (SELECT book_id, COUNT(*) AS total_copies,
                      SUM(CASE WHEN status = 'Available' THEN 1 ELSE 0 END) AS free_copies
               FROM book_copy GROUP BY book_id) k ON k.book_id = b.book_id """


def book_filter(q="", category=None, section=None, letter=""):
    """Build the WHERE part. Values always travel as bind variables."""
    parts, params = [], {}
    if q:
        parts.append("(LOWER(b.title) LIKE :q OR LOWER(a.author_name) LIKE :q OR LOWER(b.isbn) LIKE :q)")
        params["q"] = "%" + q.lower() + "%"
    if category == 0:
        parts.append("c.category_id IS NULL")
    elif category:
        parts.append("c.category_id = :cat")
        params["cat"] = category
    if section:
        parts.append("s.section_id = :sec")
        params["sec"] = section
    if letter:
        parts.append("UPPER(SUBSTR(LTRIM(b.title), 1, 1)) = :letter")
        params["letter"] = letter
    return (" WHERE " + " AND ".join(parts) if parts else ""), params


def get_books(skip=0, take=10 ** 7, **filters):
    where, params = book_filter(**filters)
    data = rows("""SELECT b.book_id, b.title, b.edition, b.isbn, b.no_of_pages, b.book_language,
                          a.author_name, s.section_id, s.section_name, c.category_id, c.category_name,
                          NVL(k.total_copies, 0) AS total_copies, NVL(k.free_copies, 0) AS free_copies"""
                + BOOK_FROM + COPIES + where + " ORDER BY " + ORDER + PAGE, skip=skip, take=take, **params)
    for b in data:
        b["tone"] = (b["category_id"] or 0) % 6
    return data


def count_books(**filters):
    where, params = book_filter(**filters)
    return int(rows("SELECT COUNT(*) AS n" + BOOK_FROM + where, **params)[0]["n"])


LOANS = """
    SELECT i.issue_id, i.member_id, m.full_name, b.book_id, b.title,
           bc.copy_number, i.issue_date, i.return_date,
           i.no_of_days_allowed, i.issued_by, i.received_by, i.fine_amount
    FROM issue_return i
    JOIN member m ON m.member_id = i.member_id
    JOIN book_copy bc ON bc.copy_id = i.copy_id
    JOIN book b ON b.book_id = bc.book_id """


def add_loan_facts(data):
    for r in data:
        days = r["no_of_days_allowed"]
        days = RULES["issue_days"] if days is None else int(days)
        r["due_date"] = r["issue_date"] + timedelta(days=days) if r["issue_date"] else None
        r["late_days"] = 0
        if r["return_date"] is None and r["due_date"]:
            r["late_days"] = max((date.today() - r["due_date"].date()).days, 0)
        r["state"] = ("Returned" if r["return_date"] else "Overdue" if r["late_days"] else "Issued")
        r["fine"] = (r["fine_amount"] or 0) if r["return_date"] else r["late_days"] * RULES["fine_per_day"]
    return data


def open_loans():
    """Books that are out now, the latest ones first."""
    data = add_loan_facts(rows(LOANS + "WHERE i.return_date IS NULL ORDER BY i.issue_id"))
    return sorted(data, key=lambda r: r["due_date"] or datetime.max)


def loan_history(skip=0, take=10 ** 7, member_id=None):
    where, params = ("WHERE i.member_id = :m ", {"m": member_id}) if member_id else ("", {})
    return add_loan_facts(rows(LOANS + where + "ORDER BY i.issue_id DESC" + PAGE, skip=skip, take=take, **params))


def get_members(q="", member_id=None, ending_before=None, skip=0, take=10 ** 7):
    parts, params, order = [], {}, "UPPER(m.full_name), m.member_id"
    if q:
        parts.append("LOWER(m.full_name) LIKE :q")
        params["q"] = "%" + q.lower() + "%"
    if member_id:
        parts.append("m.member_id = :m")
        params["m"] = member_id
    if ending_before:
        parts.append("s.end_date < :soon")
        params["soon"] = ending_before
        order = "s.end_date, m.member_id"
    data = rows("""
        SELECT m.member_id, m.full_name, m.gender, m.contact_no, m.email, m.address,
               s.membership_id, s.membership_type, s.start_date, s.end_date, s.status, NVL(h.held, 0) AS held
        FROM member m
        LEFT JOIN (SELECT x.*, ROW_NUMBER() OVER (PARTITION BY x.member_id
                                 ORDER BY x.end_date DESC NULLS LAST, x.membership_id DESC) AS rn
                   FROM membership x) s ON s.member_id = m.member_id AND s.rn = 1
        LEFT JOIN (SELECT member_id, COUNT(*) AS held FROM issue_return
                   WHERE return_date IS NULL GROUP BY member_id) h ON h.member_id = m.member_id """
                + ("WHERE " + " AND ".join(parts) if parts else "") + " ORDER BY " + order + PAGE,
                skip=skip, take=take, **params)
    for m in data:
        m["held"] = int(m["held"])
        m["days_left"] = (m["end_date"].date() - date.today()).days if m["end_date"] else None
        started = not m["start_date"] or m["start_date"].date() <= date.today()
        m["active"] = bool(m["status"] == "Active" and started
                           and m["days_left"] is not None and m["days_left"] >= 0)
        m["why_not"] = ("Membership is not active" if not m["active"] else
                        "Already has %d books" % m["held"] if m["held"] >= RULES["max_books"] else "")
    return data


def subjects():
    """One bookcase for each category, with its number of books."""
    data = rows("""SELECT c.category_id AS id, c.category_name AS name, COUNT(b.book_id) AS n
                   FROM category c LEFT JOIN section s ON s.category_id = c.category_id
                   LEFT JOIN book b ON b.section_id = s.section_id
                   GROUP BY c.category_id, c.category_name ORDER BY c.category_id""")
    loose = count_books(category=0)
    if loose:
        data.append({"id": 0, "name": "Other books", "n": loose})
    for c in data:
        c["tone"] = c["id"] % 6
    return data


def sections():
    return rows("""SELECT s.section_id, s.section_name, c.category_name
                   FROM section s LEFT JOIN category c ON c.category_id = s.category_id
                   ORDER BY c.category_id, s.section_name""")


def pager(total, page, size):
    pages = max((total + size - 1) // size, 1)
    page = min(max(page or 1, 1), pages)
    return {"page": page, "pages": pages, "total": total, "skip": (page - 1) * size,
            "first": (page - 1) * size + 1 if total else 0, "last": min(page * size, total)}


# ---------- request safety ----------

@app.before_request
def check_token():
    if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
        abort(403)                             # only this computer may open the library
    session.setdefault("token", secrets.token_hex(16))
    if pool is None and request.endpoint not in ("sign_in", "alive", "static", "close_library"):
        return redirect(url_for("sign_in"))
    if READER["pin"] and request.endpoint not in READER_PAGES:
        return redirect(url_for("reader"))
    if request.method == "POST" and request.form.get("token") != session["token"]:
        flash("The page had expired. Please try again.", "bad")
        return redirect(url_for("dashboard" if pool else "sign_in"))


@app.context_processor
def shared():
    return {"token": session.get("token", ""), "rules": RULES,
            "staff": session.get("staff", "Admin"), "centre": CENTRE,
            "centre_urdu": CENTRE_URDU, "maker": MAKER, "maker_phone": MAKER_PHONE, "reading": bool(READER["pin"]),
            "looks": LOOKS, "look": LOOK["name"], "logo": logo_file(),
            "logo_age": int(logo_file().stat().st_mtime) if logo_file() else 0}


@app.template_filter("d")
def fmt_date(value):
    return "%d %s" % (value.day, value.strftime("%b %Y")) if value else "-"


@app.template_filter("n")
def fmt_number(value):
    return "{:,}".format(int(value or 0))


BACK_TO = {"add_section": "books", "edit_book": "books", "remove_book": "books", "edit_member": "members", "add_book": "books", "add_copy": "books", "import_books": "import_books",
           "add_member": "members", "renew": "members", "issue": "issue", "return_book": "loans"}


@app.errorhandler(oracledb.Error)
def db_error(err):
    if request.method == "POST":
        flash(friendly(err), "bad")
        if request.endpoint in ("edit_book", "edit_member"):
            return redirect(request.path)
        return redirect(url_for(BACK_TO.get(request.endpoint, "dashboard")))
    return render_template("error.html", message=friendly(err)), 500


@app.errorhandler(ValueError)
def bad_input(err):
    flash(str(err), "bad")
    if request.endpoint in ("edit_book", "edit_member"):
        return redirect(request.path)
    return redirect(url_for(BACK_TO.get(request.endpoint, "dashboard")))


@app.errorhandler(404)
def not_found(err):
    return render_template("error.html", missing=True), 404


@app.errorhandler(413)
def too_big(err):
    flash("The file is larger than 8 MB. Choose a smaller one.", "bad")
    return redirect(url_for("dashboard" if request.path == "/logo" else "import_books"))


def field(name, required=True):
    value = request.form.get(name, "").strip()
    if required and not value:
        raise ValueError(name.replace("_", " ").capitalize() + " is required.")
    return value or None


def number(name, required=True):
    value = field(name, required)
    if value is None:
        return None
    if not (value.isascii() and value.isdigit()):
        raise ValueError(name.replace("_", " ").capitalize() + " must be a number.")
    return int(value)


def go_back(default):
    """Return to the page the button was on (only pages of this app)."""
    page = request.form.get("back")
    if page == "member":
        return redirect(url_for("member", member_id=number("back_id")))
    return redirect(url_for(page if page in ("dashboard", "loans", "members") else default))


# ---------- the hall and the bookcases ----------

@app.route("/")
def dashboard():
    out = open_loans()
    copies = rows("""SELECT COUNT(*) AS total, SUM(CASE WHEN status = 'Available' THEN 1 ELSE 0 END) AS free
                     FROM book_copy""")[0]
    soon = datetime.combine(date.today() + timedelta(days=31), clock())
    return render_template(
        "desk.html", subjects=subjects(), out=out, late=[r for r in out if r["late_days"]],
        copies=copies, expiring=get_members(ending_before=soon, take=6))


@app.post("/look")
def change_look():
    name = request.form.get("name")
    if name in LOOKS:
        LOOK["name"] = name
        cfg = configparser.ConfigParser()
        cfg.read(CONFIG)
        cfg["page"] = {"look": name}
        with open(CONFIG, "w") as f:
            cfg.write(f)
    return redirect(url_for("dashboard"))


@app.post("/logo")
def change_logo():
    upload = request.files.get("logo")
    data = upload.read() if upload else b""
    kind = next((k for start, k in LOGO_TYPES.items() if data.startswith(start)), None)
    if not kind:
        raise ValueError("Choose a PNG, JPG or WebP picture for the logo.")
    old = logo_file()
    if old:
        old.unlink()
    (BASE / "static" / ("logo." + kind)).write_bytes(data)
    flash("The logo is on every page now.", "good")
    return redirect(url_for("dashboard"))


@app.post("/reader/start")
def reader_start():
    pin = field("pin")
    if not re.fullmatch(r"[0-9]{4,8}", pin):
        flash("The PIN must be 4 to 8 digits.", "bad")
        return redirect(url_for("dashboard"))
    READER["pin"] = generate_password_hash(pin)
    return redirect(url_for("reader"))


@app.route("/reader")
def reader():
    if not READER["pin"]:
        return redirect(url_for("dashboard"))
    return render_template("reader.html", subjects=subjects())


@app.post("/reader/end")
def reader_end():
    if READER["pin"] and not check_password_hash(READER["pin"], request.form.get("pin", "")):
        time.sleep(1)
        flash("That PIN is not right. Try again.", "bad")
        return redirect(url_for("reader"))
    READER["pin"] = None
    return redirect(url_for("dashboard"))


@app.route("/subject/<int:category_id>")
def subject(category_id):
    cases = subjects()
    case = next((c for c in cases if c["id"] == category_id), None) or abort(404)
    section = request.args.get("section", type=int)
    letter = request.args.get("letter", "")[:1].upper()
    pick = {"category": category_id, "section": section}
    where, params = book_filter(**pick)
    letters = rows("SELECT UPPER(SUBSTR(LTRIM(b.title), 1, 1)) AS letter, COUNT(*) AS n" + BOOK_FROM + where +
                   " GROUP BY UPPER(SUBSTR(LTRIM(b.title), 1, 1)) ORDER BY 1", **params)
    pg = pager(count_books(letter=letter, **pick), request.args.get("page", 1, type=int), PER_PAGE)
    books = get_books(pg["skip"], PER_PAGE, letter=letter, **pick)
    out = {}
    for r in open_loans():
        out.setdefault(r["book_id"], []).append(r)
    for b in books:
        b["width"] = int(min(max(46 + (b["no_of_pages"] or 300) / 20, 58), 84))
        b["height"] = 190 + (b["book_id"] * 37) % 31
        b["cloth"] = (b["book_id"] * 7) % 10
        held = out.get(b["book_id"], [])
        coming = [r["due_date"] for r in held if r["due_date"] and not r["late_days"]]
        b["next"] = fmt_date(min(coming)) if coming else ""        # for readers: a date, never a name
        b["holders"] = [{"id": r["member_id"], "name": r["full_name"], "due": fmt_date(r["due_date"]),
                         "late": r["late_days"]} for r in held]
    parts = rows("""SELECT s.section_id, s.section_name, COUNT(b.book_id) AS n
                    FROM section s LEFT JOIN book b ON b.section_id = s.section_id
                    WHERE s.category_id = :c GROUP BY s.section_id, s.section_name
                    ORDER BY s.section_name""", c=category_id)
    return render_template("subject.html", case=case, cases=cases, parts=parts, books=books, pg=pg,
                           section=section, letter=letter, letters=[x for x in letters if x["letter"]],
                           show=request.args.get("show", type=int))


@app.route("/find-on-shelf/<int:book_id>")
def on_shelf(book_id):
    """Open the right bookcase at the page where this book stands."""
    spot = rows("""SELECT cat, rn FROM (
                     SELECT b.book_id, c.category_id AS cat, ROW_NUMBER() OVER
                            (PARTITION BY c.category_id ORDER BY """ + ORDER + ") AS rn" + BOOK_FROM + """
                   ) x WHERE book_id = :b""", b=book_id)
    if not spot:
        abort(404)
    return redirect(url_for("subject", category_id=int(spot[0]["cat"] or 0),
                            page=(int(spot[0]["rn"]) - 1) // PER_PAGE + 1, show=book_id))


@app.route("/find")
def find():
    """Answers the search boxes while the person types."""
    q, kind = request.args.get("q", "").strip()[:60], request.args.get("kind", "all")
    books, people = [], []
    if kind != "member" and (q or kind == "book"):
        books = [{"id": b["book_id"], "name": b["title"], "more": b["author_name"] or "Unknown author",
                  "free": int(b["free_copies"]), "tone": b["tone"], "subject": b["category_id"] or 0,
                  "section": b["section_name"] or ""}
                 for b in get_books(0, 20 if kind == "book" else 6, q=q)]
        if READER["pin"]:
            for b in books:
                b["url"] = url_for("subject", category_id=b["subject"], show=b["id"], letter=b["name"].strip()[:1])
    if not READER["pin"] and kind != "book" and (q or kind == "member"):
        people = [{"id": m["member_id"], "name": m["full_name"], "type": m["membership_type"] or "No membership",
                   "held": m["held"], "why_not": m["why_not"]}
                  for m in get_members(q=q, take=20 if kind == "member" else 4)]
    return {"books": books, "members": people}


# ---------- books ----------

@app.route("/books")
def books():
    q, section = request.args.get("q", "").strip(), request.args.get("section", type=int)
    pg = pager(count_books(q=q, section=section), request.args.get("page", 1, type=int), 50)
    return render_template("books.html", books=get_books(pg["skip"], 50, q=q, section=section), pg=pg, q=q,
                           section=section, sections=sections(), add=request.args.get("add"), subjects=subjects(),
                           authors=rows("SELECT author_id, author_name FROM author ORDER BY UPPER(author_name)"))


@app.post("/sections/add")
def add_section():
    """A new section, and its subject (bookcase) too when that is new."""
    subject_name = " ".join(field("subject").split())
    name = " ".join(field("section_name").split())
    known = {(c["name"] or "").strip().lower(): c["id"] for c in subjects() if c["id"]}
    category_id = known.get(subject_name.lower())
    if category_id and any((s["section_name"] or "").strip().lower() == name.lower() for s in
                           rows("SELECT section_name FROM section WHERE category_id = :c", c=category_id)):
        raise ValueError("%s already has a section called %s." % (subject_name, name))
    with pool.acquire() as con, con.cursor() as cur:
        if not category_id:
            new_id = cur.var(oracledb.NUMBER)
            cur.execute("""INSERT INTO category (category_id, category_name)
                           VALUES (category_seq.NEXTVAL, :name)
                           RETURNING category_id INTO :new_id""", {"name": subject_name, "new_id": new_id})
            category_id = int(new_id.getvalue()[0])
        cur.execute("INSERT INTO section (section_name, category_id) VALUES (:name, :c)",
                    {"name": name, "c": category_id})
        con.commit()
    flash("%s now has a section called %s. You can add books to it." % (subject_name, name), "good")
    return redirect(url_for("subject", category_id=category_id))


def insert_book(cur, data, copies):
    new_id = cur.var(oracledb.NUMBER)
    cur.execute("""INSERT INTO book (title, section_id, edition, isbn, no_of_pages,
                                     book_language, author_id, status)
                   VALUES (:title, :section_id, :edition, :isbn, :pages,
                           :lang, :author_id, 'Available')
                   RETURNING book_id INTO :new_id""", {**data, "new_id": new_id})
    book_id = int(new_id.getvalue()[0])
    for n in range(1, copies + 1):
        cur.execute("""INSERT INTO book_copy (book_id, copy_number, status)
                       VALUES (:b, :n, 'Available')""", {"b": book_id, "n": n})
    return book_id


def insert_author(cur, name, email=None, country=None):
    new_id = cur.var(oracledb.NUMBER)
    cur.execute("""INSERT INTO author (author_name, email, country) VALUES (:name, :email, :country)
                   RETURNING author_id INTO :new_id""",
                {"name": name, "email": email, "country": country, "new_id": new_id})
    return int(new_id.getvalue()[0])


def author_ids():
    return {" ".join(a["author_name"].split()).lower(): a["author_id"]
            for a in rows("SELECT author_id, author_name FROM author") if a["author_name"]}


def book_form(book_id=0):
    """Read the book form, and stop an ISBN that another book already has."""
    data = {"title": " ".join(field("title").split()), "section_id": number("section_id"),
            "edition": field("edition", False), "isbn": field("isbn", False),
            "pages": number("pages", False), "lang": field("language", False)}
    if data["isbn"]:
        same = rows("SELECT title FROM book WHERE LOWER(isbn) = :i AND book_id <> :b",
                    i=data["isbn"].lower(), b=book_id)
        if same:
            raise ValueError("%s already has this ISBN." % same[0]["title"])
    return data, " ".join(field("author").split())


@app.route("/books/<int:book_id>/edit", methods=["GET", "POST"])
def edit_book(book_id):
    if request.method == "POST":
        data, author = book_form(book_id)
        known = author_ids()
        with pool.acquire() as con, con.cursor() as cur:
            data["author_id"] = known.get(author.lower()) or insert_author(cur, author)
            cur.execute("""UPDATE book SET title = :title, section_id = :section_id, edition = :edition,
                                  isbn = :isbn, no_of_pages = :pages, book_language = :lang, author_id = :author_id
                           WHERE book_id = :b""", {**data, "b": book_id})
            con.commit()
        flash("The changes to %s are saved." % data["title"], "good")
        return redirect(url_for("on_shelf", book_id=book_id))
    found = rows("""SELECT b.book_id, b.title, b.edition, b.isbn, b.no_of_pages, b.book_language, b.section_id,
                           a.author_name FROM book b LEFT JOIN author a ON a.author_id = b.author_id
                    WHERE b.book_id = :b""", b=book_id) or abort(404)
    return render_template("edit_book.html", b=found[0], sections=sections(), loans=times_lent(book_id),
                           authors=rows("SELECT author_name FROM author ORDER BY UPPER(author_name)"))


def times_lent(book_id):
    return int(rows("""SELECT COUNT(*) AS n FROM issue_return i JOIN book_copy bc ON bc.copy_id = i.copy_id
                       WHERE bc.book_id = :b""", b=book_id)[0]["n"])


@app.post("/books/<int:book_id>/remove")
def remove_book(book_id):
    """Only for a book added by mistake: a book with a loan history stays."""
    if times_lent(book_id):
        raise ValueError("This book has been given to members, so it stays in the records.")
    with pool.acquire() as con, con.cursor() as cur:
        cur.execute("DELETE FROM book_copy WHERE book_id = :b", {"b": book_id})
        cur.execute("DELETE FROM book WHERE book_id = :b", {"b": book_id})
        con.commit()
    flash("The book is removed.", "good")
    return redirect(url_for("books"))


@app.post("/books/add")
def add_book():
    copies = number("copies")
    if not 1 <= copies <= 50:
        raise ValueError("Copies must be between 1 and 50.")
    data, author = book_form()
    known = author_ids()
    with pool.acquire() as con, con.cursor() as cur:
        data["author_id"] = known.get(author.lower()) or insert_author(cur, author)
        book_id = insert_book(cur, data, copies)
        con.commit()
    flash("%s is in its place on the shelf." % data["title"], "good")
    return redirect(url_for("on_shelf", book_id=book_id))


@app.post("/books/<int:book_id>/copy")
def add_copy(book_id):
    with pool.acquire() as con, con.cursor() as cur:
        cur.execute("""INSERT INTO book_copy (book_id, copy_number, status)
                       SELECT :b, NVL(MAX(copy_number), 0) + 1, 'Available'
                       FROM book_copy WHERE book_id = :b""", {"b": book_id})
        con.commit()
    flash("One more copy added.", "good")
    return redirect(url_for("on_shelf", book_id=book_id))


COLUMNS = ["title", "author", "section", "isbn", "copies", "edition", "pages", "language"]


@app.route("/books/list-format.csv")
def import_format():
    first = sections()
    line = ["Example Book", "Example Author", first[0]["section_name"] if first else "", "978-000", "2",
            "1st Edition", "250", "English"]
    out = io.StringIO()
    csv.writer(out).writerows([COLUMNS, line])
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=book_list.csv"})


@app.route("/books/import", methods=["GET", "POST"])
def import_books():
    if request.method == "GET":
        return render_template("import.html", sections=sections(), columns=COLUMNS, result=None)
    upload = request.files.get("list")
    if not upload or not upload.filename:
        raise ValueError("Choose the CSV file first.")
    try:
        text = upload.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError('Save the file in Excel as "CSV UTF-8 (Comma delimited)", then choose it again.')
    comma = ";" if text.split("\n", 1)[0].count(";") > text.split("\n", 1)[0].count(",") else ","
    reader_ = csv.DictReader(io.StringIO(text, newline=""), delimiter=comma)
    reader_.fieldnames = [(n or "").strip().lower() for n in reader_.fieldnames or []]
    missing = [c for c in ("title", "author", "section") if c not in reader_.fieldnames]
    if missing:
        raise ValueError("The first line of the file must name these columns: " + ", ".join(missing) + ".")

    places = {(s["section_name"] or "").strip().lower(): s["section_id"] for s in sections()}
    authors = author_ids()
    isbns = {r["isbn"].strip().lower() for r in rows("SELECT isbn FROM book WHERE isbn IS NOT NULL")}
    added, skipped = 0, []
    with pool.acquire() as con, con.cursor() as cur:
        for line, raw in enumerate(reader_, 2):
            r = {c: " ".join((raw.get(c) or "").split()) for c in COLUMNS}
            if not any(r.values()):
                continue
            copies, author = r["copies"] or "1", r["author"].lower()
            why = ("Title is empty" if not r["title"] else "Author is empty" if not author else
                   'There is no section called "%s"' % r["section"] if r["section"].lower() not in places else
                   "Copies must be a number from 1 to 50" if not (copies.isascii() and copies.isdigit() and 1 <= int(copies) <= 50) else
                   "Pages must be a number" if r["pages"] and not (r["pages"].isascii() and r["pages"].isdigit()) else
                   "This ISBN is already in the library" if r["isbn"] and r["isbn"].lower() in isbns else "")
            if not why:
                cur.execute("SAVEPOINT one_book")
                try:
                    author_id = authors.get(author) or insert_author(cur, r["author"])
                    insert_book(cur, {"title": r["title"], "section_id": places[r["section"].lower()],
                                      "edition": r["edition"] or None, "isbn": r["isbn"] or None,
                                      "pages": int(r["pages"]) if r["pages"] else None,
                                      "lang": r["language"] or None, "author_id": author_id}, int(copies))
                    authors[author] = author_id
                    isbns.add(r["isbn"].lower())
                    added += 1
                    continue
                except oracledb.DatabaseError as err:
                    cur.execute("ROLLBACK TO one_book")
                    why = friendly(err)
            skipped.append({"line": line, "title": r["title"] or "(no title)", "why": why})
        con.commit()
    return render_template("import.html", sections=sections(), columns=COLUMNS,
                           result={"added": added, "skipped": skipped})


# ---------- members ----------

@app.route("/members")
def members():
    q = request.args.get("q", "").strip()
    where, params = (" WHERE LOWER(full_name) LIKE :q", {"q": "%" + q.lower() + "%"}) if q else ("", {})
    total = int(rows("SELECT COUNT(*) AS n FROM member" + where, **params)[0]["n"])
    pg = pager(total, request.args.get("page", 1, type=int), 40)
    return render_template(
        "members.html", members=get_members(q=q, skip=pg["skip"], take=40), pg=pg, q=q,
        types=rows("SELECT membership_type_id, membership_type FROM membership_types ORDER BY 1"),
        categories=rows("SELECT mem_category_id, membership_category FROM membership_category ORDER BY 1"))


@app.route("/members/<int:member_id>")
def member(member_id):
    found = get_members(member_id=member_id) or abort(404)
    return render_template("member.html", m=found[0], loans=loan_history(0, 100, member_id),
                           holding=found[0]["held"])


@app.route("/members/<int:member_id>/edit", methods=["GET", "POST"])
def edit_member(member_id):
    if request.method == "POST":
        with pool.acquire() as con, con.cursor() as cur:
            cur.execute("""UPDATE member SET full_name = :name, gender = :gender, contact_no = :phone,
                                  email = :email, address = :address WHERE member_id = :m""",
                        {"name": field("full_name"), "gender": field("gender"), "phone": field("contact_no"),
                         "email": field("email", False), "address": field("address", False), "m": member_id})
            con.commit()
        flash("The changes are saved.", "good")
        return redirect(url_for("member", member_id=member_id))
    found = get_members(member_id=member_id) or abort(404)
    return render_template("edit_member.html", m=found[0])


@app.post("/members/add")
def add_member():
    person = {"name": field("full_name"), "gender": field("gender"), "cnic": field("cnic"),
              "phone": field("contact_no"), "email": field("email", False),
              "address": field("address", False)}
    type_id, cat_id = number("membership_type_id"), number("mem_category_id")
    with pool.acquire() as con, con.cursor() as cur:
        new_id = cur.var(oracledb.NUMBER)
        cur.execute("""INSERT INTO member (full_name, gender, cnic, contact_no, email, address)
                       VALUES (:name, :gender, :cnic, :phone, :email, :address)
                       RETURNING member_id INTO :new_id""", {**person, "new_id": new_id})
        member_id = int(new_id.getvalue()[0])
        cur.execute("""INSERT INTO membership
                         (membership_id, member_id, membership_type_id, membership_type,
                          start_date, end_date, status, mem_category_id)
                       SELECT membership_seq.NEXTVAL, :m, t.membership_type_id, t.membership_type,
                              TRUNC(SYSDATE), ADD_MONTHS(TRUNC(SYSDATE), 12), 'Active', :c
                       FROM membership_types t WHERE t.membership_type_id = :t""",
                    {"m": member_id, "c": cat_id, "t": type_id})
        con.commit()
    flash("Member added with a 12-month membership.", "good")
    return redirect(url_for("member", member_id=member_id))


@app.post("/memberships/<int:membership_id>/renew")
def renew(membership_id):
    call("renew_membership", [membership_id])
    flash("Membership renewed. The old dates are saved in the history.", "good")
    return go_back("members")


# ---------- give and take back ----------

@app.route("/issue", methods=["GET", "POST"])
def issue():
    if request.method == "POST":
        staff, member_id, book_id = field("staff"), number("member_id"), number("book_id")
        session["staff"] = staff
        free = rows("""SELECT MIN(copy_id) AS copy_id FROM book_copy
                       WHERE book_id = :b AND status = 'Available'""", b=book_id)[0]["copy_id"]
        if free is None:
            raise ValueError("No copy of this book is on the shelf now.")
        call("issue_book", [member_id, int(free), staff])
        done = loan_history(0, 1, member_id)[0]
        flash("%s is with %s. It is due back on %s." % (done["title"], done["full_name"],
                                                        fmt_date(done["due_date"])), "good")
        return redirect(url_for("dashboard"))
    pick_m, pick_b = request.args.get("member", type=int), request.args.get("book", type=int)
    who = get_members(member_id=pick_m) if pick_m else []
    what = rows("SELECT book_id, title FROM book WHERE book_id = :b", b=pick_b) if pick_b else []
    return render_template("issue.html", due=fmt_date(date.today() + timedelta(days=RULES["issue_days"])),
                           who=who[0] if who and not who[0]["why_not"] else None, what=what[0] if what else None)


@app.route("/loans")
def loans():
    show, pg = request.args.get("show", "open"), None
    if show == "all":
        total = int(rows("SELECT COUNT(*) AS n FROM issue_return")[0]["n"])
        pg = pager(total, request.args.get("page", 1, type=int), 50)
        data = loan_history(pg["skip"], 50)
    else:
        data = [r for r in open_loans() if show != "overdue" or r["late_days"]]
    return render_template("loans.html", loans=data, show=show, pg=pg)


@app.post("/loans/<int:issue_id>/return")
def return_book(issue_id):
    call("return_book", [issue_id, session.get("staff", "Admin")])
    fine = rows("SELECT fine_amount FROM issue_return WHERE issue_id = :i", i=issue_id)[0]["fine_amount"] or 0
    flash("Book returned. " + ("Fine to collect: Rs %d." % fine if fine else "No fine."), "good")
    return go_back("loans")


# ---------- reports ----------

EXPORTS = {
    "loans": (loan_history, ["issue_id", "member_id", "full_name", "book_id", "title", "copy_number",
                             "issue_date", "due_date", "return_date", "state", "late_days", "fine"]),
    "books": (get_books, ["book_id", "title", "author_name", "section_name", "category_name",
                          "book_language", "no_of_pages", "total_copies", "free_copies"]),
    "members": (get_members, ["member_id", "full_name", "gender", "membership_type",
                              "end_date", "days_left", "active"]),
}


@app.route("/reports")
def reports():
    first = date.today().replace(day=1)
    months = []
    for _ in range(12):
        months.insert(0, first)
        first = (first - timedelta(days=1)).replace(day=1)
    given = rows("SELECT issue_date FROM issue_return WHERE issue_date >= :d",
                 d=datetime.combine(months[0], clock()))
    per_month = [{"name": m.strftime("%b"), "full": m.strftime("%B %Y"),
                  "n": sum((g["issue_date"].year, g["issue_date"].month) == (m.year, m.month) for g in given)}
                 for m in months]
    top = rows("""SELECT b.title, COUNT(*) AS n FROM issue_return i
                  JOIN book_copy bc ON bc.copy_id = i.copy_id JOIN book b ON b.book_id = bc.book_id
                  GROUP BY b.book_id, b.title ORDER BY COUNT(*) DESC, b.title""" + PAGE, skip=0, take=6)
    fines = rows("SELECT NVL(SUM(fine_amount), 0) AS n FROM issue_return")[0]["n"]
    return render_template("reports.html", per_month=per_month, top=top, fines=fines, subjects=subjects(),
                           lent=sum(m["n"] for m in per_month))


@app.route("/reports/<name>.csv")
def export(name):
    if name not in EXPORTS:
        abort(404)
    source, columns = EXPORTS[name]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    for r in source():
        writer.writerow([r[c].strftime("%Y-%m-%d") if isinstance(r[c], datetime) else r[c] for c in columns])
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=library_%s.csv" % name})


# ---------- start ----------

def find_services():
    """Ask the Oracle listener which services are running on this computer."""
    try:
        text = subprocess.run(["lsnrctl", "status"], capture_output=True, text=True, timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = re.findall(r'Service "([^"]+)"', text)
    return [s for s in dict.fromkeys(found)
            if not s.upper().endswith("XDB") and s.upper() != "CLREXTPROC"
            and not re.fullmatch(r"[0-9a-fA-F]{32}(\..*)?", s)]


def settings():
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG)
    return cfg


def why_not(problems):
    """Turn Oracle's answer into words that say what to do."""
    text = " ".join(problems)
    if "ORA-01017" in text:
        return "That password is not right. Check Caps Lock and try again."
    if "ORA-28000" in text:
        return "Oracle has locked this user after too many wrong passwords. Unlock it in SQL*Plus first."
    if "ORA-00942" in text:
        return "Oracle opened, but this user has no library tables. Check the user name."
    if "PLS-00201" in text or "ORA-06550" in text:
        return "PKG_LIBRARY is missing or not valid in this database."
    if "DPY-6005" in text or "ORA-12541" in text:
        return "Oracle is not running. Start its services in Windows, then try again."
    return "Oracle said: " + (problems[0] if problems else "no database was found on this computer.")


def open_database(user, password, service=""):
    """Open the library with this password. Returns an empty text, or what went wrong."""
    global pool
    cfg = settings()
    saved = cfg["oracle"] if cfg.has_section("oracle") else {}
    host, port = saved.get("host", "localhost"), int(saved.get("port", "1521"))
    services = [service or saved.get("service", "")] if service or saved.get("service") else find_services()
    problems = []
    for name in services[:4]:
        dsn = "%s:%d/%s" % (host, port, name)
        try:
            with oracledb.connect(user=user, password=password, dsn=dsn) as con, con.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM book")
            pool = oracledb.create_pool(user=user, password=password, dsn=dsn, min=1, max=4, increment=1)
            load_rules()
        except oracledb.Error as err:
            pool = None
            problems.append(str(err).splitlines()[0])
            continue
        cfg["oracle"] = {"host": host, "port": str(port), "service": name, "user": user}
        with open(CONFIG, "w") as f:
            cfg.write(f)
        return ""
    return why_not(problems)


WRONG = {"count": 0}


@app.route("/open", methods=["GET", "POST"])
def sign_in():
    if pool:
        return redirect(url_for("dashboard"))
    cfg = settings()
    saved = dict(cfg["oracle"]) if cfg.has_section("oracle") else {}
    problem, user = "", saved.get("user", "LIBRARY")
    if request.method == "POST":
        user = request.form.get("user", "").strip() or user
        if WRONG["count"] >= 5:               # Oracle locks a user after ten wrong passwords
            problem = "Five wrong passwords. Close the library, check the password in SQL*Plus, and start again."
        else:
            problem = open_database(user, request.form.get("password", ""), request.form.get("service", "").strip())
            if not problem:
                return redirect(url_for("dashboard"))
            WRONG["count"] += "password is not right" in problem
            time.sleep(0.5)
    return render_template("open.html", problem=problem, user=user,
                           ask_service=bool(problem) and "password" not in problem)


# Two copies are the same only when the folder and the program are the same.
BUILD = hashlib.sha256(str(BASE).encode() + Path(__file__).read_bytes()).hexdigest()[:16]


@app.route("/alive")
def alive():
    return "szic-library " + BUILD


@app.post("/close")
def close_library():
    threading.Timer(1, os._exit, [0]).start()
    return render_template("closed.html")


def port_answer(port):
    """What is on this port: "" nothing, "same" this copy, "older" another copy, "other" something else."""
    with socket.socket() as test:
        test.settimeout(0.5)
        if test.connect_ex(("127.0.0.1", port)) != 0:
            return ""
    try:
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open("http://127.0.0.1:%d/alive" % port, timeout=3) as page:
            text = page.read(60).decode("ascii", "replace")
    except (OSError, ValueError):
        return "other"
    if not text.startswith("szic-library"):
        return "other"
    return "same" if text == "szic-library " + BUILD else "older"


def close_older(port):
    """Press "Close the library" in an older copy, so the new one is what opens."""
    base = "http://127.0.0.1:%d" % port
    web = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                      urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    try:
        with web.open(base + "/books/import", timeout=10) as page:
            token = re.search(r'name="token" value="([0-9a-f]+)"', page.read().decode("utf-8", "replace"))
        if token:
            web.open(base + "/close", urllib.parse.urlencode({"token": token[1]}).encode(), timeout=10).close()
    except OSError:
        pass
    for _ in range(12):
        if not port_answer(port):
            return
        time.sleep(0.5)


def main():
    if sys.stdout is None or sys.stderr is None:      # started from the desktop icon, without a window
        sys.stdout = sys.stderr = open(BASE / "library.log", "w", encoding="utf-8", buffering=1)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    look = settings().get("page", "look", fallback="")
    if look in LOOKS:
        LOOK["name"] = look
    port = WEB_PORT
    while port < WEB_PORT + 20:
        answer = port_answer(port)
        if answer == "older":
            close_older(port)
            answer = port_answer(port)
        if answer == "same":                          # already open: only show it again
            webbrowser.open("http://127.0.0.1:%d" % port)
            return
        if not answer:
            break
        port += 1
    address = "http://127.0.0.1:%d" % port
    print("Library is running at", address)
    threading.Timer(1.2, webbrowser.open, [address]).start()
    app.run(host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
