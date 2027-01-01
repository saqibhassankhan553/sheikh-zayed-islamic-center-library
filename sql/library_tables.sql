-- LibTech: tables, number sequences and ID triggers (Oracle 19c)
-- Run this FIRST, as the LIBRARY user, in a new empty schema.
-- Then run library_rules.sql.
-- Do not run it on a library that already has tables. It stops at the first error.

WHENEVER SQLERROR EXIT FAILURE ROLLBACK

-- 1. Tables. A parent table always comes before the tables that point to it.

-- Subjects, such as Fiqh or History
CREATE TABLE category (
  category_id   NUMBER PRIMARY KEY,
  category_name VARCHAR2(100) NOT NULL
);

-- Sections inside a subject
CREATE TABLE section (
  section_id   NUMBER PRIMARY KEY,
  section_name VARCHAR2(100) NOT NULL,
  category_id  NUMBER REFERENCES category (category_id)
);

-- Writers of the books
CREATE TABLE author (
  author_id       NUMBER PRIMARY KEY,
  author_name     VARCHAR2(100) NOT NULL,
  email           VARCHAR2(40),
  contactno       VARCHAR2(16),
  gender          VARCHAR2(10),
  designation     VARCHAR2(20),
  department_name VARCHAR2(50),
  country         VARCHAR2(20),
  address         VARCHAR2(100),
  picture         BLOB
);

-- One row for each title
CREATE TABLE book (
  book_id       NUMBER PRIMARY KEY,
  title         VARCHAR2(200) NOT NULL,
  section_id    NUMBER REFERENCES section (section_id),
  edition       VARCHAR2(50),
  isbn          VARCHAR2(50),
  no_of_pages   NUMBER,
  book_language VARCHAR2(30),
  author_id     NUMBER REFERENCES author (author_id),
  status        VARCHAR2(20)
);

-- One row for each real copy on the shelf
CREATE TABLE book_copy (
  copy_id     NUMBER PRIMARY KEY,
  book_id     NUMBER REFERENCES book (book_id),
  copy_number NUMBER,
  status      VARCHAR2(20)
);

-- People who use the library
CREATE TABLE member (
  member_id      NUMBER PRIMARY KEY,
  full_name      VARCHAR2(100) NOT NULL,
  gender         VARCHAR2(20),
  cnic           VARCHAR2(20),
  contact_no     VARCHAR2(20),
  email          VARCHAR2(100),
  address        VARCHAR2(255),
  member_picture BLOB
);

-- Fixed list: Student, Employee, Teacher, Private
CREATE TABLE membership_types (
  membership_type_id NUMBER PRIMARY KEY,
  membership_type    VARCHAR2(50)
);

-- Fixed list: SZIC Student, SZIC Teacher, Employee, Private
CREATE TABLE membership_category (
  mem_category_id     NUMBER PRIMARY KEY,
  membership_category VARCHAR2(30)
);

-- Library cards, with start and end dates
CREATE TABLE membership (
  membership_id      NUMBER PRIMARY KEY,
  member_id          NUMBER REFERENCES member (member_id),
  membership_type_id NUMBER REFERENCES membership_types (membership_type_id),
  membership_type    VARCHAR2(50),
  start_date         DATE,
  end_date           DATE,
  status             VARCHAR2(10),
  mem_category_id    NUMBER REFERENCES membership_category (mem_category_id)
);

-- Old dates of renewed cards. library_rules.sql adds three more columns
CREATE TABLE membership_history (
  history_id    NUMBER PRIMARY KEY,
  member_id     NUMBER REFERENCES member (member_id),
  membership_id NUMBER REFERENCES membership (membership_id),
  change_date   DATE
);

-- Every loan. return_date is empty while the book is out
CREATE TABLE issue_return (
  issue_id           NUMBER PRIMARY KEY,
  member_id          NUMBER REFERENCES member (member_id),
  copy_id            NUMBER REFERENCES book_copy (copy_id),
  issue_date         DATE,
  return_date        DATE,
  no_of_days_allowed NUMBER,
  issued_by          VARCHAR2(100),
  received_by        VARCHAR2(100),
  fine_amount        NUMBER(10,2)
);

-- 2. Sequences. Each one gives the next free ID number.
CREATE SEQUENCE category_seq START WITH 1 INCREMENT BY 1;
CREATE SEQUENCE section_seq START WITH 1 INCREMENT BY 1;
CREATE SEQUENCE author_seq START WITH 1 INCREMENT BY 1;
CREATE SEQUENCE book_seq START WITH 1 INCREMENT BY 1;
CREATE SEQUENCE book_copy_seq START WITH 1 INCREMENT BY 1;
CREATE SEQUENCE member_seq START WITH 1 INCREMENT BY 1;
CREATE SEQUENCE membership_seq START WITH 1 INCREMENT BY 1;
CREATE SEQUENCE membership_history_seq START WITH 1 INCREMENT BY 1;
CREATE SEQUENCE issue_return_seq START WITH 1 INCREMENT BY 1;

-- 3. ID triggers. If a new row has no ID, the trigger takes one from the sequence.

CREATE TRIGGER trg_category_id
BEFORE INSERT ON category
FOR EACH ROW
WHEN (NEW.category_id IS NULL)
BEGIN
  :NEW.category_id := category_seq.NEXTVAL;
END;
/

CREATE TRIGGER trg_section_id
BEFORE INSERT ON section
FOR EACH ROW
WHEN (NEW.section_id IS NULL)
BEGIN
  :NEW.section_id := section_seq.NEXTVAL;
END;
/

CREATE TRIGGER trg_author_id
BEFORE INSERT ON author
FOR EACH ROW
WHEN (NEW.author_id IS NULL)
BEGIN
  :NEW.author_id := author_seq.NEXTVAL;
END;
/

CREATE TRIGGER trg_book_id
BEFORE INSERT ON book
FOR EACH ROW
WHEN (NEW.book_id IS NULL)
BEGIN
  :NEW.book_id := book_seq.NEXTVAL;
END;
/

CREATE TRIGGER trg_book_copy_id
BEFORE INSERT ON book_copy
FOR EACH ROW
WHEN (NEW.copy_id IS NULL)
BEGIN
  :NEW.copy_id := book_copy_seq.NEXTVAL;
END;
/

CREATE TRIGGER trg_member_id
BEFORE INSERT ON member
FOR EACH ROW
WHEN (NEW.member_id IS NULL)
BEGIN
  :NEW.member_id := member_seq.NEXTVAL;
END;
/

CREATE TRIGGER trg_membership_id
BEFORE INSERT ON membership
FOR EACH ROW
WHEN (NEW.membership_id IS NULL)
BEGIN
  :NEW.membership_id := membership_seq.NEXTVAL;
END;
/

CREATE TRIGGER trg_membership_history_id
BEFORE INSERT ON membership_history
FOR EACH ROW
WHEN (NEW.history_id IS NULL)
BEGIN
  :NEW.history_id := membership_history_seq.NEXTVAL;
END;
/

CREATE TRIGGER trg_issue_return_id
BEFORE INSERT ON issue_return
FOR EACH ROW
WHEN (NEW.issue_id IS NULL)
BEGIN
  :NEW.issue_id := issue_return_seq.NEXTVAL;
END;
/

-- 4. Fixed lists that the Add member form needs
INSERT INTO membership_types (membership_type_id, membership_type) VALUES (1, 'Student');
INSERT INTO membership_types (membership_type_id, membership_type) VALUES (2, 'Employee');
INSERT INTO membership_types (membership_type_id, membership_type) VALUES (3, 'Teacher');
INSERT INTO membership_types (membership_type_id, membership_type) VALUES (4, 'Private');

INSERT INTO membership_category (mem_category_id, membership_category) VALUES (1, 'SZIC Student');
INSERT INTO membership_category (mem_category_id, membership_category) VALUES (2, 'SZIC Teacher');
INSERT INTO membership_category (mem_category_id, membership_category) VALUES (3, 'Employee');
INSERT INTO membership_category (mem_category_id, membership_category) VALUES (4, 'Private');

COMMIT;

WHENEVER SQLERROR CONTINUE
