# LibTech: Library Management System

A library system for the Sheikh Zayed Islamic Centre (SZIC) library, built on Oracle 19c, PL/SQL and Python.

![Home page](docs/home.png)

## What it does

- **Browse like a real library.** Each subject is a bookcase, and each book opens like a book.
- **Give and take back books.** The due date and late fine are worked out by the database.
- **Manage members.** Library cards, 12-month renewals and a history of old dates.
- **Add thousands of books.** One by one, or as a list from Excel, with a clear reason for every line that is refused.
- **Reader screen.** Students can search the shelves without seeing any member's details.
- **Reports.** Monthly loans, popular books, and CSV files for Excel and Power BI.

| A subject | Members | Reports |
|---|---|---|
| ![Bookcase](docs/subject.png) | ![Members](docs/members.png) | ![Reports](docs/reports.png) |

The pictures show sample data.

## How it is built

| Part | Used for |
|---|---|
| Oracle 19c | Books, copies, members, memberships and loans |
| SQL (`sql/library_tables.sql`) | 11 tables with their links, ID numbers, and the membership lists |
| PL/SQL (`sql/library_rules.sql`) | Every rule: 3-book limit, active membership, no double issue, fines, renewal |
| Python, Flask and python-oracledb | The web application, with bind variables and page-by-page loading |
| HTML, CSS and JavaScript | The interface, with no outside libraries |

The rules live in the database, so they hold for every program that uses it.

## Run it

You need Windows, Python, and an Oracle 19c database with an empty user called `library`.

1. Sign in to SQL*Plus as the library user and run `sql/library_tables.sql`. It makes the tables.
2. Run `sql/library_rules.sql`. It adds the library rules.
3. Double-click `start.bat`. The first start prepares the app and puts **SZIC Library** on the desktop.
4. Type the Oracle password in the page that opens.

## Author

Saqib Hassan Khan, [github.com/saqibhassankhan553](https://github.com/saqibhassankhan553)
