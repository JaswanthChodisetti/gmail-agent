"""Shortlist parser for placement attachment documents.

Parses XLSX, CSV, and PDF attachments from placement emails to extract
candidate lists (roll numbers, emails), then matches them against stored
student profiles in the database.

Usage:
    from backend.shortlist_parser import parse_attachment, match_students
    candidates = await parse_attachment(file_bytes, filename)
    matches = match_students(candidates, session)
"""

import csv
import io
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass


logger = logging.getLogger(__name__)


@dataclass
class ShortlistCandidate:
    """A single candidate extracted from a shortlist attachment."""
    roll_number: Optional[str] = None
    email: Optional[str] = None
    name: Optional[str] = None
    source_file: str = ""
    row_index: int = 0


# Common column name patterns for roll numbers
ROLL_NUMBER_PATTERNS = [
    r"(roll\s*no\.?|rollnumber|rn|id|student.id|register.no)",
    r"(enrollment|admision|admission|USN|register|reg\s*no)",
]

# Common column name patterns for emails
EMAIL_PATTERNS = [
    r"\bemail\b",
    r"mail\s*(address)?",
    r"gmail\s*(address)?",
]

# Common column name patterns for names
NAME_PATTERNS = [
    r"\bname\b",
    r"student.*name",
]

# Pattern to match VIT-style roll numbers (e.g., 23BCE7065, 22MCA1001)
VIT_ROLL_PATTERN = re.compile(r'\b(\d{2}[A-Z]{2,4}\d{5})\b', re.IGNORECASE)

# Pattern to match any alphanumeric roll number format
GENERIC_ROLL_PATTERN = re.compile(
    r'\b([A-Z]{2,5}[- ]?\d{4,8}|[A-Z]{2,5}-?[A-Z]{1,3}-?\d+|\d{2}[A-Z]{2,4}\d{4,8})\b',
    re.IGNORECASE
)


def _normalize_column_name(col: str) -> str:
    """Normalize a column name for matching."""
    if not col:
        return ""
    return col.lower().strip().replace(" ", "").replace("_", "")


def _is_roll_number_column(col: str) -> bool:
    """Check if a column is likely to contain roll numbers."""
    normalized = _normalize_column_name(col)

    # Check against known patterns
    for pattern in ROLL_NUMBER_PATTERNS:
        if re.search(pattern, col, re.IGNORECASE):
            return True

    # Direct matches
    if normalized in ["rollno", "rollnumber", "rn", "id", "studentid",
                       "enrollment", "registration", "register"]:
        return True

    return False


def _is_email_column(col: str) -> bool:
    """Check if a column is likely to contain emails."""
    normalized = _normalize_column_name(col)

    for pattern in EMAIL_PATTERNS:
        if re.search(pattern, col, re.IGNORECASE):
            return True

    if normalized in ["email", "emailid", "emailaddress", "gmail", "contactemail"]:
        return True

    return False


def _is_name_column(col: str) -> bool:
    """Check if a column is likely to contain names."""
    normalized = _normalize_column_name(col)

    for pattern in NAME_PATTERNS:
        if re.search(pattern, col, re.IGNORECASE):
            return True

    if normalized in ["name", "studentname", "fullname"]:
        return True

    return False


def parse_xlsx(data: bytes, filename: str) -> List[ShortlistCandidate]:
    """Parse an XLSX file and extract candidate information."""
    try:
        import openpyxl
    except ImportError:
        return []

    candidates = []
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        rows = list(ws.iter_rows(values_only=True))

        if not rows:
            continue

        # Find header row (first row with text values)
        header_row_idx = 0
        headers = [str(h).strip() if h else "" for h in rows[0]]

        # Identify column indices
        roll_col_indices = []
        email_col_indices = []
        name_col_indices = []

        for idx, header in enumerate(headers):
            if _is_roll_number_column(header):
                roll_col_indices.append(idx)
            elif _is_email_column(header):
                email_col_indices.append(idx)
            elif _is_name_column(header):
                name_col_indices.append(idx)

        # If no identifiable columns, try common positions
        if not roll_col_indices and not email_col_indices:
            # First column is often roll number
            roll_col_indices = [0]
            # Second column might be name
            if len(headers) > 1:
                name_col_indices = [1]

        # Process data rows
        for row_idx, row in enumerate(rows[1:], start=1):
            if not row or all(cell is None for cell in row):
                continue

            roll_numbers = []
            emails = []
            name = None

            for col_idx in roll_col_indices:
                if col_idx < len(row) and row[col_idx]:
                    value = str(row[col_idx]).strip().upper()
                    # Clean up common issues
                    value = re.sub(r'[^\w.-]', '', value)
                    if len(value) >= 4:
                        roll_numbers.append(value)

            for col_idx in email_col_indices:
                if col_idx < len(row) and row[col_idx]:
                    value = str(row[col_idx]).strip()
                    if '@' in value and '.' in value:
                        emails.append(value.lower())

            for col_idx in name_col_indices:
                if col_idx < len(row) and row[col_idx]:
                    name = str(row[col_idx]).strip()
                    break

            # Also scan entire row for roll number patterns
            for cell in row:
                if cell:
                    cell_str = str(cell).strip()
                    matches = GENERIC_ROLL_PATTERN.findall(cell_str)
                    for match in matches:
                        if match.upper() not in roll_numbers:
                            roll_numbers.append(match.upper())

                    # Check for email patterns
                    if '@' in cell_str and '.' in cell_str:
                        if cell_str not in emails:
                            emails.append(cell_str.lower())

            # Create candidate entries
            if roll_numbers or emails:
                if roll_numbers:
                    for rn in roll_numbers:
                        candidate = ShortlistCandidate(
                            roll_number=rn,
                            email=emails[0] if emails else None,
                            name=name,
                            source_file=filename,
                            row_index=row_idx,
                        )
                        candidates.append(candidate)
                elif emails:
                    candidate = ShortlistCandidate(
                        email=emails[0],
                        name=name,
                        source_file=filename,
                        row_index=row_idx,
                    )
                    candidates.append(candidate)

    wb.close()
    return candidates


def parse_csv(data: bytes, filename: str, delimiter: str = ',') -> List[ShortlistCandidate]:
    """Parse a CSV file and extract candidate information."""
    try:
        content = data.decode('utf-8')
        # Try different encodings if UTF-8 fails
    except UnicodeDecodeError:
        try:
            content = data.decode('latin-1')
        except UnicodeDecodeError:
            content = data.decode('utf-8', errors='ignore')

    reader = csv.reader(io.StringIO(content), delimiter=delimiter)

    try:
        headers = next(reader)
    except StopIteration:
        return []

    headers = [h.strip() for h in headers]

    # Identify column indices
    roll_col_indices = []
    email_col_indices = []
    name_col_indices = []

    for idx, header in enumerate(headers):
        if _is_roll_number_column(header):
            roll_col_indices.append(idx)
        elif _is_email_column(header):
            email_col_indices.append(idx)
        elif _is_name_column(header):
            name_col_indices.append(idx)

    # Fallback: assume first column is roll number
    if not roll_col_indices and len(headers) > 0:
        roll_col_indices = [0]
        if len(headers) > 1:
            name_col_indices = [1]

    candidates = []

    for row_idx, row in enumerate(reader, start=1):
        if not row or all(not cell.strip() for cell in row):
            continue

        roll_numbers = []
        emails = []
        name = None

        # Get values from identified columns
        for col_idx in roll_col_indices:
            if col_idx < len(row):
                value = row[col_idx].strip().upper()
                if value and len(value) >= 3:
                    roll_numbers.append(value)

        for col_idx in email_col_indices:
            if col_idx < len(row):
                value = row[col_idx].strip()
                if value and '@' in value:
                    emails.append(value.lower())

        for col_idx in name_col_indices:
            if col_idx < len(row):
                value = row[col_idx].strip()
                if value:
                    name = value
                    break

        # Scan all cells for patterns
        for cell in row:
            if cell:
                cell_str = cell.strip()
                matches = GENERIC_ROLL_PATTERN.findall(cell_str)
                for match in matches:
                    if match.upper() not in roll_numbers:
                        roll_numbers.append(match.upper())

                if '@' in cell_str and '.' in cell_str:
                    if cell_str not in emails:
                        emails.append(cell_str.lower())

        if roll_numbers or emails:
            if roll_numbers:
                for rn in roll_numbers:
                    candidate = ShortlistCandidate(
                        roll_number=rn,
                        email=emails[0] if emails else None,
                        name=name,
                        source_file=filename,
                        row_index=row_idx,
                    )
                    candidates.append(candidate)
            elif emails:
                candidate = ShortlistCandidate(
                    email=emails[0],
                    name=name,
                    source_file=filename,
                    row_index=row_idx,
                )
                candidates.append(candidate)

    return candidates


def parse_pdf(data: bytes, filename: str) -> List[ShortlistCandidate]:
    """Parse a PDF file and extract candidate information."""
    try:
        import pdfplumber
    except ImportError:
        return []

    candidates = []

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            full_text = ""
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    full_text += text + "\n"

            # Try to find tables first
            for page_num, page in enumerate(pdf.pages):
                tables = page.extract_tables()
                for table_idx, table in enumerate(tables):
                    if not table or len(table) < 2:
                        continue

                    # First row is typically headers
                    headers = [str(cell).strip().lower() if cell else "" for cell in table[0]]
                    data_rows = table[1:]

                    # Identify columns
                    roll_cols = []
                    email_cols = []
                    name_cols = []

                    for idx, header in enumerate(headers):
                        if _is_roll_number_column(header):
                            roll_cols.append(idx)
                        elif _is_email_column(header):
                            email_cols.append(idx)
                        elif _is_name_column(header):
                            name_cols.append(idx)

                    # If no headers identified, assume first two columns are roll and name
                    if not roll_cols and len(headers) >= 2:
                        roll_cols = [0]
                        name_cols = [1] if len(headers) > 1 else []

                    for row in data_rows:
                        if not row or all(not cell.strip() for cell in row if cell):
                            continue

                        roll_numbers = []
                        emails = []
                        name = None

                        for col_idx in roll_cols:
                            if col_idx < len(row) and row[col_idx]:
                                value = str(row[col_idx]).strip().upper()
                                if len(value) >= 3:
                                    roll_numbers.append(value)

                        for col_idx in email_cols:
                            if col_idx < len(row) and row[col_idx]:
                                value = str(row[col_idx]).strip()
                                if '@' in value:
                                    emails.append(value.lower())

                        for col_idx in name_cols:
                            if col_idx < len(row) and row[col_idx]:
                                name = str(row[col_idx]).strip()
                                break

                        if roll_numbers or emails:
                            if roll_numbers:
                                for rn in roll_numbers:
                                    candidates.append(ShortlistCandidate(
                                        roll_number=rn,
                                        email=emails[0] if emails else None,
                                        name=name,
                                        source_file=f"{filename}(page{page_num+1})",
                                        row_index=0,
                                    ))
                            elif emails:
                                candidates.append(ShortlistCandidate(
                                    email=emails[0],
                                    name=name,
                                    source_file=f"{filename}(page{page_num+1})",
                                    row_index=0,
                                ))

            # Fallback: extract text and search for patterns
            if not candidates:
                roll_matches = set(GENERIC_ROLL_PATTERN.findall(full_text))
                email_matches = set(re.findall(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', full_text))

                for rn in roll_matches:
                    candidates.append(ShortlistCandidate(
                        roll_number=rn.upper(),
                        source_file=filename,
                    ))

                for email in email_matches:
                    candidates.append(ShortlistCandidate(
                        email=email.lower(),
                        source_file=filename,
                    ))

    except Exception as e:
        logger.error(f"PDF parsing failed: {e}")

    return candidates


async def parse_attachment(
    file_data: bytes,
    filename: str,
    content_type: Optional[str] = None
) -> Dict[str, Any]:
    """Parse an attachment and extract candidate information.

    Args:
        file_data: Raw bytes of the attachment
        filename: Original filename
        content_type: MIME type of the attachment

    Returns:
        Dictionary with candidates list and metadata
    """
    filename_lower = filename.lower()

    candidates = []

    if filename_lower.endswith('.xlsx'):
        candidates = parse_xlsx(file_data, filename)
    elif filename_lower.endswith('.xls'):
        # Legacy Excel - try openpyxl first, fallback to xlrd
        candidates = parse_xlsx(file_data, filename)
    elif filename_lower.endswith('.csv'):
        # Detect delimiter
        sample = file_data[:1024].decode('utf-8', errors='ignore')
        if '\t' in sample:
            delimiter = '\t'
        elif ';' in sample and ',' not in sample:
            delimiter = ';'
        else:
            delimiter = ','
        candidates = parse_csv(file_data, filename, delimiter=delimiter)
    elif filename_lower.endswith('.pdf'):
        candidates = parse_pdf(file_data, filename)
    else:
        # Try CSV as fallback for unknown extensions
        candidates = parse_csv(file_data, filename)

    # Deduplicate by roll number or email
    seen_rolls = set()
    seen_emails = set()
    unique_candidates = []

    for candidate in candidates:
        key = None
        if candidate.roll_number:
            key = f"roll:{candidate.roll_number}"
            if candidate.roll_number in seen_rolls:
                continue
            seen_rolls.add(candidate.roll_number)
        elif candidate.email:
            key = f"email:{candidate.email}"
            if candidate.email in seen_emails:
                continue
            seen_emails.add(candidate.email)

        unique_candidates.append(candidate)

    return {
        "source_file": filename,
        "total_found": len(unique_candidates),
        "roll_numbers_found": sum(1 for c in unique_candidates if c.roll_number),
        "emails_found": sum(1 for c in unique_candidates if c.email),
        "candidates": [c.__dict__ for c in unique_candidates],
    }


def match_students(
    parsed_result: Dict[str, Any],
    students: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Match parsed candidates against student profiles.

    Args:
        parsed_result: Result from parse_attachment
        students: List of student dictionaries from database

    Returns:
        Dictionary with match results
    """
    # Build lookup indexes
    roll_to_student = {}
    email_to_student = {}

    for student in students:
        if student.get("roll_number"):
            roll_to_student[student["roll_number"].upper()] = student
        if student.get("email"):
            email_to_student[student["email"].lower()] = student

    matches = []
    unmatched = []

    for candidate_data in parsed_result.get("candidates", []):
        candidate_roll = candidate_data.get("roll_number")
        candidate_email = candidate_data.get("email")

        if candidate_roll and candidate_roll in roll_to_student:
            student = roll_to_student[candidate_roll]
            matches.append({
                "match_type": "roll_number",
                "candidate": candidate_data,
                "student_id": student["id"],
                "student_name": student["name"],
                "student_email": student.get("email"),
                "confidence": 1.0,
            })
        elif candidate_email and candidate_email in email_to_student:
            student = email_to_student[candidate_email]
            matches.append({
                "match_type": "email",
                "candidate": candidate_data,
                "student_id": student["id"],
                "student_name": student["name"],
                "student_email": candidate_email,
                "confidence": 0.9,
            })
        else:
            unmatched.append(candidate_data)

    return {
        "file_source": parsed_result["source_file"],
        "total_parsed": parsed_result["total_found"],
        "matched_count": len(matches),
        "unmatched_count": len(unmatched),
        "matches": matches,
        "unmatched": unmatched,
    }
