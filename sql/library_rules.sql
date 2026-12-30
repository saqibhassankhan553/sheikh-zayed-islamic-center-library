-- Library rules: triggers and PKG_LIBRARY (Oracle 19c)
-- Run as the LIBRARY user, after the tables exist.

ALTER TABLE membership_history ADD (
  old_start_date DATE,
  old_end_date   DATE,
  action         VARCHAR2(20)
);

-- A copy becomes Issued or Available by itself
CREATE OR REPLACE TRIGGER trg_copy_status
AFTER INSERT OR UPDATE OF return_date ON issue_return
FOR EACH ROW
BEGIN
  UPDATE book_copy
  SET status = CASE WHEN :NEW.return_date IS NULL THEN 'Issued' ELSE 'Available' END
  WHERE copy_id = :NEW.copy_id;
END;
/

-- One copy cannot go to two members. The row is locked while it is checked.
CREATE OR REPLACE TRIGGER trg_check_copy
BEFORE INSERT ON issue_return
FOR EACH ROW
WHEN (NEW.return_date IS NULL)
DECLARE
  v_status book_copy.status%TYPE;
BEGIN
  SELECT status INTO v_status FROM book_copy WHERE copy_id = :NEW.copy_id FOR UPDATE;
  IF v_status <> 'Available' THEN
    RAISE_APPLICATION_ERROR(-20001, 'Yeh copy available nahi hai');
  END IF;
END;
/

-- Only a member with an active membership can take a book
CREATE OR REPLACE TRIGGER trg_check_member
BEFORE INSERT ON issue_return
FOR EACH ROW
WHEN (NEW.return_date IS NULL)
DECLARE
  v_count NUMBER;
BEGIN
  SELECT COUNT(*) INTO v_count
  FROM membership
  WHERE member_id = :NEW.member_id
  AND status = 'Active'
  AND TRUNC(SYSDATE) BETWEEN TRUNC(start_date) AND TRUNC(end_date);
  IF v_count = 0 THEN
    RAISE_APPLICATION_ERROR(-20002, 'Membership active nahi hai');
  END IF;
END;
/

CREATE OR REPLACE PACKAGE pkg_library AS
  c_max_books    CONSTANT NUMBER := 3;
  c_issue_days   CONSTANT NUMBER := 14;
  c_fine_per_day CONSTANT NUMBER := 10;
  c_renew_months CONSTANT NUMBER := 12;

  PROCEDURE issue_book (p_member_id IN NUMBER, p_copy_id IN NUMBER, p_issued_by IN VARCHAR2);
  PROCEDURE return_book (p_issue_id IN NUMBER, p_received_by IN VARCHAR2);
  PROCEDURE renew_membership (p_membership_id IN NUMBER, p_months IN NUMBER DEFAULT c_renew_months);
END pkg_library;
/

CREATE OR REPLACE PACKAGE BODY pkg_library AS

  PROCEDURE issue_book (p_member_id IN NUMBER, p_copy_id IN NUMBER, p_issued_by IN VARCHAR2) AS
    v_member member.member_id%TYPE;
    v_count  NUMBER;
  BEGIN
    BEGIN
      SELECT member_id INTO v_member FROM member WHERE member_id = p_member_id FOR UPDATE;
    EXCEPTION
      WHEN NO_DATA_FOUND THEN
        RAISE_APPLICATION_ERROR(-20004, 'Yeh member maujood nahi hai');
    END;

    SELECT COUNT(*) INTO v_count
    FROM issue_return
    WHERE member_id = p_member_id AND return_date IS NULL;

    IF v_count >= c_max_books THEN
      RAISE_APPLICATION_ERROR(-20005, 'Member ki book limit poori ho chuki hai');
    END IF;

    INSERT INTO issue_return (member_id, copy_id, issue_date, no_of_days_allowed, issued_by)
    VALUES (p_member_id, p_copy_id, SYSDATE, c_issue_days, p_issued_by);
  END issue_book;

  PROCEDURE return_book (p_issue_id IN NUMBER, p_received_by IN VARCHAR2) AS
    v_row       issue_return%ROWTYPE;
    v_late_days NUMBER;
  BEGIN
    SELECT * INTO v_row FROM issue_return WHERE issue_id = p_issue_id FOR UPDATE;

    IF v_row.return_date IS NOT NULL THEN
      RAISE_APPLICATION_ERROR(-20006, 'Yeh kitab pehle hi wapas ho chuki hai');
    END IF;

    v_late_days := GREATEST(
      TRUNC(SYSDATE) - (TRUNC(v_row.issue_date) + NVL(v_row.no_of_days_allowed, c_issue_days)), 0);

    UPDATE issue_return
    SET return_date = SYSDATE,
        received_by = p_received_by,
        fine_amount = v_late_days * c_fine_per_day
    WHERE issue_id = p_issue_id;
  EXCEPTION
    WHEN NO_DATA_FOUND THEN
      RAISE_APPLICATION_ERROR(-20007, 'Yeh issue ID maujood nahi hai');
  END return_book;

  PROCEDURE renew_membership (p_membership_id IN NUMBER, p_months IN NUMBER DEFAULT c_renew_months) AS
    v_old membership%ROWTYPE;
  BEGIN
    SELECT * INTO v_old FROM membership WHERE membership_id = p_membership_id FOR UPDATE;

    INSERT INTO membership_history
      (member_id, membership_id, change_date, old_start_date, old_end_date, action)
    VALUES
      (v_old.member_id, v_old.membership_id, SYSDATE, v_old.start_date, v_old.end_date, 'RENEWED');

    UPDATE membership
    SET start_date = CASE WHEN TRUNC(end_date) < TRUNC(SYSDATE) THEN TRUNC(SYSDATE) ELSE start_date END,
        end_date   = ADD_MONTHS(GREATEST(TRUNC(end_date), TRUNC(SYSDATE)), p_months),
        status     = 'Active'
    WHERE membership_id = p_membership_id;
  EXCEPTION
    WHEN NO_DATA_FOUND THEN
      RAISE_APPLICATION_ERROR(-20003, 'Yeh membership maujood nahi hai');
  END renew_membership;

END pkg_library;
/
