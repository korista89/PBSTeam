import logging
import uuid
import gspread
from app.core.config import settings
import pandas as pd
import re
import time
from typing import Optional, List, Dict, Any, Union
from app.adapters.sheets.client import (
    get_cached, set_cached, invalidate_cache,
    get_sheets_client, safe_get_all_records, safe_get_all_values,
    current_sheet_url, open_main_sheet, open_pw_sheet,
)
from app.adapters.sheets.resilience import SheetUnavailable, invalidate_worksheet_lookups
from app.core.time import now_kst
from app.core.privacy import mask_name

logger = logging.getLogger(__name__)

CACHE_TTL = 60  # Increased to 60 seconds to mitigate API limits in Vercel containers

# Last successfully loaded Users rows. Kept outside _cache on purpose: clear_cache()
# resets _cache entries, but a Sheets outage (e.g. 429 read quota) must not make every
# signed-in user look "not found" and turn into a spurious 401.
_users_last_good: Optional[List[Dict[str, Any]]] = None


class UserStoreUnavailable(Exception):
    """The Users worksheet could not be read and no previously loaded copy exists."""

def _with_retry(fn, retries: int = 3, delay: float = 1.0, stop_on: tuple = ()):
    """일시적인 Google Sheets API 오류(429 등)에 견고하도록 짧게 재시도한다.
    safe_get_all_values가 이미 쓰던 패턴을 시트/워크시트 열기 등 다른 호출에도 재사용.
    stop_on에 넣은 예외(예: WorksheetNotFound)는 재시도 없이 즉시 다시 던진다 —
    "없어서" 실패한 것과 "API가 일시적으로 응답 안 해서" 실패한 것을 구분하기 위함."""
    last_err = None
    for i in range(retries):
        try:
            return fn()
        except stop_on:
            raise
        except SheetUnavailable:
            raise
        except Exception as e:
            last_err = e
            if i < retries - 1:
                time.sleep(delay)
    raise last_err


def get_main_worksheet():
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return None

    try:
        sheet = open_main_sheet(client)
        primary_names = ["Log_Main", "BehaviorLogs1", "BehaviorLogs", "설문지 응답 시트1", "설문지 응답 1", "Form Responses 1", "시트1"]
        existing_ws = {ws.title: ws for ws in sheet.worksheets()}

        for name in primary_names:
            if name in existing_ws:
                return existing_ws[name]

        logger.error("CRITICAL_DATA_CONTRACT_ERROR: 'Log_Main' sheet not found in spreadsheet")
        return None
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error connecting to sheet: {e}")
        return None

def fetch_evaluation_sentences():
    """Fetch all records from '평가문장' worksheet with caching."""
    cached = get_cached("svc:evaluation_sentences", ttl=3600)
    if cached:
        return cached
    client = get_sheets_client()
    if not client:
        return []
    try:
        sheet = open_pw_sheet(client)
        ws = sheet.worksheet(settings.DAILY_LOG_SHEET)
        records = safe_get_all_records(ws)
        set_cached("svc:evaluation_sentences", records)
        return records
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error fetching evaluation sentences: {e}")
        return []

# clear_cache(key)가 함께 지울 어댑터 캐시 접두어
_CLEAR_ALSO = {
    "records": ("records", "sheet:log-main"),
    "users": ("users", "sheet:users"),
    "tierstatus": ("tierstatus", "sheet:tier-status"),
    "board": ("board", "sheet:board"),
    "meeting_notes": ("meeting:notes", "sheet:meeting_notes"),
    "daily_cico": ("sheet:cico",),
    "holidays": ("config:holidays",),
}


def clear_cache(key: Optional[str] = None, keep: tuple = (), max_age: Optional[float] = None,
                lookups: bool = True):
    """Invalidate cached Sheet reads.

    key=None clears everything except the keys listed in ``keep`` (and their
    adapter-cache counterparts), so a live-refresh can drop screen data without
    also forcing an extra Users read on every request.

    max_age (seconds, key=None only) limits the clear to entries older than that,
    for periodic polls that only need "recent enough" data. A clear without
    max_age also drops cached worksheet lookups (unless lookups=False) so newly
    created sheets appear; worksheets created on this instance invalidate them anyway.
    """
    if key:
        invalidate_cache(f"svc:{key}")
        for prefix in _CLEAR_ALSO.get(key, (key,)):
            invalidate_cache(prefix)
        return
    kept = tuple(p for k in keep for p in (f"svc:{k}", k, f"sheet:{k}"))
    invalidate_cache(keep=kept, max_age=max_age)
    if max_age is None and lookups:
        invalidate_worksheet_lookups()

def normalize_date_string(date_str: str) -> str:
    """Normalize typical forms date format 'YYYY. M. D.' or similar to 'YYYY-MM-DD'."""
    if not date_str:
        return ""
    date_str = str(date_str).strip()
    import re
    match = re.search(r'(\d{4})[^\d]+(\d{1,2})[^\d]+(\d{1,2})', date_str)
    if match:
        return f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"

    m2 = re.search(r'^\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*$', date_str)
    if m2:
        return f"{m2.group(1)}-{int(m2.group(2)):02d}-{int(m2.group(3)):02d}"

    return date_str

# 2026.9.10 폼 개편으로 추가된 조치유형별 보고서 항목: 짧은 키 -> Log_Main 실제 헤더
FORM_REPORT_HEADERS = {
    "제지_경위": "[제지] 방어 및 보호를 위한 제지를 사용하게 된 경위",
    "제지_방법": "[제지] 방어 및 보호를 위한 제지에 사용한 방법",
    "제지_사후조치_특기사항": "[제지] 부상자 치료 등 사후조치 관련 특기사항 (누가 어디를 다쳐서 어떻게 조치했는지)",
    "제지_법적의무_확인": "[제지]  법적 의무 실행 여부 확인",
    # 2026.9월 하순 실제 구글폼 편집 결과에 맞춰 헤더 문자열을 동기화(직접
    # 응답해서 확인함) — 아래 세 개는 애초 설계안과 실제 폼 문구가 달랐다.
    "개별학생교육지원_시간": "[개별학생교육지원] 개별학생교육지원을 실시한 시간 (24시간대기준) - 예: 11:30~12:10 (30분)",
    "개별학생교육지원_교사": "[개별학생교육지원] 개별학생교육지원을 담당한 교사",
    "개별학생교육지원_경위": "[개별학생교육지원] 개별학생교육지원을 실시하게 된 경위",
    "개별학생교육지원_장소_신규": "[개별학생교육지원] 개별학생교육지원 장소",
    "개별학생교육지원_내용_회복과정": "[개별학생교육지원] 개별학생교육지원 내용 및 회복 과정",
    "개별학생교육지원_사후조치_특기사항": "[개별학생교육지원] 부상자 치료, 가정학습 등 사후조치 관련 특기사항 (누가 어디를 다쳐서 어떻게 조치했는지)",
    "개별학생교육지원_법적의무_확인": "[개별학생교육지원]  법적 의무 실행 여부 확인",
    "상해_대상자": "[상해] 상해를 입은 사람",
    "상해_경위": "[상해]  상해가 발생하게 된 경위",
    "상해_사후조치_특기사항": "[상해]  부상자 치료 등 사후조치 관련 특기사항 (누가 어디를 다쳐서 어떻게 조치했는지)",
    "상해_후속조치_확인": "[상해]  후속 조치 여부 확인",
}


from app.services.log_normalize import StudentIndex, canonical_slots, parse_occurrence_count, is_vacation_week


def map_log_row(row: dict, code: str = "") -> dict:
    """Log_Main 한 행(헤더→값) → 사이트 전체가 쓰는 기록 dict. 보고서 미리보기도 이 함수를 거쳐 저장본과 같게 만든다."""
    name = str(row.get("학생명", row.get("이름", row.get("학생", "")))).strip()
    code = code or str(row.get("학생코드", row.get("코드번호", row.get("코드", "")))).strip()
    date_val = str(row.get("발생날짜", row.get("행동발생날짜", row.get("행동발생 날짜", row.get("날짜", ""))))).strip()
    time_val = canonical_slots(row.get("시간대(위기행동 시작 시간 기준)", row.get("시간대", row.get("시간대 (복수)", row.get("시간대(복수)", "")))))
    behavior_type = str(row.get("행동 유형(핵심 행동으로 택1, 추가 설명 필요 시 특기사항란 기입)", row.get("행동유형", row.get("행동유형(핵심행동으로택1)", row.get("(주요)행동유형", row.get("주요행동유형", "")))))).strip()
    ts_val = str(row.get("타임스탬프", row.get("Timestamp", row.get("입력일", "")))).strip()
    log_id = str(row.get("Log_ID", "")).strip()


    # 2026.9.10 폼 개편: O/X 2지선다이던 위기조치 문항이 4지선다(제지/개별학생교육지원/
    # 상해만발생/X)로 바뀌었다. 기존 코드 전체가 "O"로 시작하는지로 위기여부를 판단하므로,
    # 새 문항의 값을 여기서 그 컨벤션으로 정규화해 다른 파일을 일일이 고치지 않게 한다.
    _raw_action = str(row.get(
        "방어 및 보호를 위한 제지 / 개별학생교육지원 / 본인·타인 상해 발생 여부",
        row.get("물리적제지, 3/4호분리지도,본인/타인상해 발생 여부",
                row.get("물리적제지여부", row.get("분리지도 여부", row.get("물리적제지", ""))))
    )).strip()
    _ACTION_TYPE_TO_OX = {
        "방어 및 보호를 위한 제지": "O(제지)",
        "개별학생교육지원": "O(개별학생교육지원)",
        "본인/타인상해만 발생": "O(상해발생)",
        "X - 보고서 작성 불필요": "X(보고서 작성 불필요)",
    }
    restraint_val = _ACTION_TYPE_TO_OX.get(_raw_action, _raw_action)

    mapped_row = {
        "행동발생날짜": normalize_date_string(date_val),
        "시간대": time_val,
        "장소": str(row.get("행동 발생 장소(위기행동 시작 장소 기준)", row.get("행동 발생 장소", row.get("행동발생장소", row.get("장소", ""))))).strip(),
        "강도": str(row.get("강도(1~5)", row.get("강도(1~5점 척도)", row.get("강도", "")))).strip(),
        "행동유형": behavior_type,
        "기능": str(row.get("추정기능(이번 행동을 통해 파악된 기능)", row.get("기능(이번 행동을 통해 파악된 기능)", row.get("기능", row.get("추정기능", ""))))).strip(),
        "결과": str(row.get("결과", row.get("C_후속결과", ""))).strip(),
        "학생명": name,
        "학생코드": code,
        "코드번호": str(row.get("코드번호", code)).strip(),
        "입력교사명": str(row.get("입력교사명", row.get("교사명", row.get("입력자", "")))).strip(),
        "타임스탬프": ts_val,
        "특기사항": str(row.get("특기사항(기타)", row.get("특기사항", row.get("비고", row.get("기타", ""))))).strip(),
        "물리적제지여부": restraint_val,
        "제지유형_원문": _raw_action,
        "배경사건": str(row.get("배경사건 - 오늘 평소와 다른 점이 있었나요? (복수 선택 가능)", "")).strip(),
        "선행사건": str(row.get("선행사건 - 행동 직전에 무엇이 있었나요?   (복수 선택 가능)", "")).strip(),
        "후속결과": str(row.get("후속결과 - 행동 직후 무엇이 달라졌나요?   (복수 선택 가능)", "")).strip(),
        "발생횟수": row.get("발생횟수(한 에피소드 당 1회로 입력 권장)", row.get("발생횟수", row.get("발생빈도", 1))),
        "Log_ID": log_id,
        "Status": str(row.get("Status", "Approved")),
        "Source": str(row.get("Source", "Google Forms")),
        "Approval_Meta": str(row.get("Approval_Meta", ""))
    }

    crisis_headers = [
        "발생 시 지도교사",
        "1차_개별학생교육지원_시간", "1차_개별학생교육지원_장소", "1차_개별학생교육지원_교사",
        "2차_개별학생교육지원_시간", "2차_개별학생교육지원_장소", "2차_개별학생교육지원_교사",
        "A_배경_선행사건", "B_나타난_위기행동", "C_후속결과",
        "1차_경위", "2차_경위", "1차_관찰기록", "2차_관찰기록",
        "부상자_치료_시간", "부상자_치료_내용",
        "관리자_보고_시간", "관리자_보고_내용",
        "학부모_알림_시간", "학부모_알림_내용",
        "학생_상담_시간", "학생_상담_내용",
        "학부모_상담_시간", "학부모_상담_내용",
        "긴급회의_시간", "긴급회의_내용"
    ]

    crisis_details = {}
    has_crisis = False
    for ch in crisis_headers:
        val = str(row.get(ch, "")).strip()
        crisis_details[ch] = val
        if val:
            has_crisis = True

    if has_crisis:
        mapped_row["crisis_details"] = crisis_details

    # 2026.9.10 폼 개편으로 추가된 조치유형별(제지/개별학생교육지원/상해) 보고서
    # 섹션 — 질문 제목 앞에 [제지]/[개별학생교육지원]/[상해] 구분자를 붙여 시트
    # 컬럼이 서로 겹치지 않게 만든 것들만 읽는다(구분자 없는 중복 컬럼은 어느 값이
    # 맞는지 알 수 없어 일부러 읽지 않음 — 폼에서 정리되면 추가).
    form_report_headers = FORM_REPORT_HEADERS
    form_report_details = {}
    has_form_report = False
    for short_key, header_text in form_report_headers.items():
        val = str(row.get(header_text, "")).strip()
        form_report_details[short_key] = val
        if val:
            has_form_report = True

    if has_form_report:
        mapped_row["form_report_details"] = form_report_details

    return mapped_row

def is_blank_log_row(name: str, code: str, date_val: str, ts_val: str) -> bool:
    """학생·코드·날짜·입력시각이 모두 비면 실제 기록이 아니다(폼 응답 삭제·정리로 남은 빈 행, Log_ID만 남은 행)."""
    return not (name or code or date_val or ts_val)


def fetch_all_records(force_refresh: bool = False):
    cached = None if force_refresh else get_cached("svc:records")
    if cached:
        return cached

    client = get_sheets_client()
    if not client or not current_sheet_url():
        return []

    try:
        sheet = open_main_sheet(client)
        all_worksheets = sheet.worksheets()

        exclude_titles = {
            "Users", "TierStatus", "CICODaily", "PW_기록", "PW_수업가이드", "PW_협의록",
            "StudentCodes", "평가문장", "Board", "MeetingNotes", "대시보드", "Dashboard"
        }

        candidate_names = ["Log_Main", "BehaviorLogs1", "BehaviorLogs", "설문지 응답 시트1", "설문지 응답 1", "Form Responses 1", "시트1"]

        ws_by_title = {ws.title: ws for ws in all_worksheets}
        target_worksheets = []

        for name in candidate_names:
            if name in ws_by_title and ws_by_title[name] not in target_worksheets:
                target_worksheets.append(ws_by_title[name])

        if not target_worksheets:
            for ws in all_worksheets:
                if ws.title not in exclude_titles:
                    target_worksheets.append(ws)

        seen_keys = set()
        student_index = None
        mapped_values = []

        for ws in target_worksheets:
            try:
                ws_records = safe_get_all_records(ws)
                if not ws_records:
                    continue

                # Check if worksheet looks like behavior log records
                sample = ws_records[0] if ws_records else {}
                has_behavior_columns = any(
                    k in sample for k in [
                        "학생명", "행동유형(핵심행동으로택1)", "(주요)행동유형", "행동유형",
                        "행동발생날짜", "행동발생 날짜", "타임스탬프", "Timestamp", "장소", "행동 발생 장소"
                    ]
                )
                if not has_behavior_columns and len(ws_records) > 0:
                    continue

                for idx, row in enumerate(ws_records):
                    if str(row.get("Status", "")).strip() == "Deleted":  # 삭제 표시된 기록은 어디에도 쓰지 않는다
                        continue
                    name = str(row.get("학생명", row.get("이름", row.get("학생", "")))).strip()
                    code = str(row.get("학생코드", row.get("코드번호", row.get("코드", "")))).strip()
                    date_val = str(row.get("발생날짜", row.get("행동발생날짜", row.get("행동발생 날짜", row.get("날짜", ""))))).strip()
                    time_val = str(row.get("시간대(위기행동 시작 시간 기준)", row.get("시간대", row.get("시간대 (복수)", row.get("시간대(복수)", ""))))).strip()
                    behavior_type = str(row.get("행동 유형(핵심 행동으로 택1, 추가 설명 필요 시 특기사항란 기입)", row.get("행동유형", row.get("행동유형(핵심행동으로택1)", row.get("(주요)행동유형", row.get("주요행동유형", "")))))).strip()
                    ts_val = str(row.get("타임스탬프", row.get("Timestamp", row.get("입력일", "")))).strip()
                    log_id = str(row.get("Log_ID", "")).strip()

                    if is_blank_log_row(name, code, date_val, ts_val):  # 빈 행은 기록 수·학생 화면에 섞이지 않게 건너뛴다
                        continue

                    # Deduplicate across multiple worksheets
                    if log_id:
                        dedup_key = f"log_id:{log_id}"
                    elif name and (date_val or ts_val):
                        dedup_key = f"{name}_{date_val}_{time_val}_{behavior_type}_{ts_val}"
                    else:
                        dedup_key = f"row_{ws.title}_{idx}"

                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)

                    # 폼 행은 학생코드 칸이 비어 있다 → 명단으로 연결(이름이 겹치면 첫 학생에게 붙이지 않고 비워 둔다)
                    if student_index is None:
                        student_index = StudentIndex(fetch_student_status())
                    code, link = student_index.resolve(name, code)

                    mapped = map_log_row(row, code)
                    mapped["학생연결"] = link
                    mapped_values.append(mapped)
            except SheetUnavailable:
                raise
            except Exception as ws_err:
                logger.error(f"Error reading records from worksheet '{ws.title}': {ws_err}")

        set_cached("svc:records", mapped_values)
        return mapped_values
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error fetching records: {e}")
        return []


def get_student_codes_worksheet():
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return None

    try:
        sheet = open_main_sheet(client)
        # Try to open "StudentCodes" tab, create if not exists
        try:
            return sheet.worksheet("StudentCodes")
        except gspread.WorksheetNotFound:
            logger.info("Creating 'StudentCodes' worksheet...")
            # Create with headers: Code, Name, Memo
            ws = sheet.add_worksheet(title="StudentCodes", rows=500, cols=10)
            ws.append_row(["Code", "Name", "Memo"])
            return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error accessing StudentCodes worksheet: {e}")
        return None

def fetch_student_codes():
    ws = get_student_codes_worksheet()
    if not ws:
        return {}

    try:
        records = safe_get_all_records(ws)
        # Return dict: {Name: Code} for fast masking
        # Filter out empty names
        code_map = {}
        for r in records:
            name = str(r.get('Name', '')).strip()
            code = str(r.get('Code', '')).strip()
            if name and code:
                code_map[name] = code
        return code_map
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error fetching codes: {e}")
        return {}

def update_student_codes(new_codes: list):
    """
    new_codes: list of dicts [{'Code': '...', 'Name': '...', 'Memo': '...'}]
    Replaces the entire sheet content (simplest for now) or updates rows.
    For simplicity and reliability, we'll clear and re-write if the list is full.
    """
    ws = get_student_codes_worksheet()
    if not ws:
        return {"error": "Sheet not accessible"}

    try:
        # Prepare data for upload
        # Headers
        data = [["Code", "Name", "Memo"]]
        for item in new_codes:
            data.append([item.get('Code'), mask_name(item.get('Name')), item.get('Memo', '')])

        ws.clear()
        # Updated for gspread 6.x: specify range explicitly
        ws.update(range_name='A1', values=data, value_input_option='RAW')
        return {"message": "Codes updated successfully"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error updating codes: {e}")
        return {"error": str(e)}


# =============================
# Users (Authentication) Worksheet
# =============================
def get_users_worksheet():
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return None

    try:
        sheet = open_main_sheet(client)
        try:
            return sheet.worksheet("Users")
        except gspread.WorksheetNotFound:
            logger.info("Creating 'Users' worksheet...")
            ws = sheet.add_worksheet(title="Users", rows=110, cols=5)
            # Check if Memo column exists, if not add it
            headers = ws.row_values(1)
            if "Memo" not in headers:
                ws.update_cell(1, len(headers) + 1, "Memo")
        except gspread.WorksheetNotFound:
            logger.info("Creating 'Users' worksheet...")
            ws = sheet.add_worksheet(title="Users", rows=110, cols=10)
            ws.append_row(["ID", "Password", "Role", "ClassID", "ClassName", "Name", "Phone", "Email", "LastLogin", "Memo"])
            # Initialize admin accounts (1-10)
            for i in range(1, 11):
                ws.append_row([str(i), "admin123", "admin", "", "", f"Admin {i}", "", "", "", ""])
            # Initialize teacher accounts (11-100)
            for i in range(11, 101):
                ws.append_row([str(i), "teacher123", "teacher", "", "", f"Teacher {i}", "", "", "", ""])
            return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error accessing Users worksheet: {e}")
        return None

def fetch_all_users(strict: bool = False):
    """Return Users rows.

    On a Sheets read failure the last successfully loaded copy is served. With
    strict=True and no copy available, raises UserStoreUnavailable instead of
    returning [] so callers can tell "store down" apart from "user not found".
    """
    global _users_last_good

    cached_users = get_cached("svc:users")
    if cached_users:
        return cached_users

    records = None
    try:
        ws = get_users_worksheet()
        if ws:
            records = safe_get_all_records(ws)
    except Exception as e:  # includes SheetUnavailable: fall back below
        logger.error(f"Error fetching users: {e}")

    if records:
        set_cached("svc:users", records)
        _users_last_good = records
        return records

    if _users_last_good:
        logger.info("Users worksheet unavailable; serving last known Users rows")
        return _users_last_good
    if strict:
        raise UserStoreUnavailable("Users worksheet is temporarily unavailable")
    return []

def create_user(user_data: dict):
    """
    Create a new user in the 'Users' sheet with canonical Argon2id hashed password.
    user_data: {ID, Password, Role, Name, Phone, Email, ClassID, ClassName}
    """
    client = get_sheets_client()
    if not client: return {"error": "Sheet not accessible"}
    if not current_sheet_url():
        return {"error": "Sheet not accessible"}

    try:
        sheet = open_main_sheet(client)
        try:
            ws = sheet.worksheet("Users")
        except gspread.WorksheetNotFound:
            return {"error": "Users sheet not found"}

        # Check if user already exists
        all_records = safe_get_all_records(ws)
        for r in all_records:
            if str(r.get("ID")) == str(user_data.get("ID")):
                return {"error": "User ID already exists"}

        # Canonical boundary: Enforce Argon2id hashing before storage write
        plain_pw = str(user_data.get("Password", ""))
        if not plain_pw:
            return {"error": "Password cannot be empty"}

        from app.core.security import hash_password
        user_row_data = dict(user_data)
        user_row_data["Password"] = hash_password(plain_pw)

        # Prepare row according to sheet headers
        headers = ws.row_values(1)
        row = []
        for h in headers:
            row.append(user_row_data.get(h, ""))

        ws.append_row(row)
        clear_cache("users")
        return {"message": f"User {user_data.get('ID')} created successfully"}

    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.error(f"Error creating user: {e}")
        else:
            logger.error("Error creating user")
        return {"error": str(e)}

def delete_user(user_id: str):
    """
    Delete a user from the 'Users' sheet.
    """
    client = get_sheets_client()
    if not client: return {"error": "Sheet not accessible"}
    if not current_sheet_url():
        return {"error": "Sheet not accessible"}

    try:
        sheet = open_main_sheet(client)
        ws = sheet.worksheet("Users")

        cell = ws.find(user_id, in_column=1) # Assuming ID is in Column 1
        if not cell:
            return {"error": "User not found"}

        ws.delete_rows(cell.row)
        clear_cache("users")
        return {"message": f"User {user_id} deleted successfully"}

    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.error(f"Error deleting user: {e}")
        else:
            logger.error("Error deleting user")
        return {"error": str(e)}

def get_user_by_id(user_id: str, strict: bool = False):
    users = fetch_all_users(strict=strict)
    for r in users:
        if str(r.get('ID')) == str(user_id):
            return r
    return None

def update_user_password(user_id: str, new_password: str):
    """
    Admin password change: Hashes plaintext new_password with Argon2id and updates the Users sheet.
    Exact password characters (including any leading/trailing spaces) are preserved without stripping.
    """
    if not user_id or not new_password:
        return {"error": "User ID and new password are required"}

    ws = get_users_worksheet()
    if not ws:
        return {"error": "Sheet not accessible"}

    try:
        from app.core.security import hash_password
        hashed_pw = hash_password(str(new_password))

        records = safe_get_all_records(ws)
        pw_col = 2
        try:
            headers = ws.row_values(1)
            for h_idx, h in enumerate(headers):
                if str(h).strip().lower() == "password":
                    pw_col = h_idx + 1
                    break
        except SheetUnavailable:
            raise
        except Exception:
            pass

        for idx, r in enumerate(records):
            if str(r.get('ID')) == str(user_id):
                # Row index is idx + 2 (1 for header, 1 for 0-index)
                ws.update_cell(idx + 2, pw_col, hashed_pw)
                clear_cache("users")
                return {"message": "비밀번호가 성공적으로 변경되었습니다."}
        return {"error": "User not found"}
    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.error(f"Error updating password: {e}")
        else:
            logger.error("Error updating password")
        return {"error": str(e)}

def update_user_passwords_bulk(new_passwords: Dict[str, str]) -> List[str]:
    """여러 계정 비밀번호를 한 번 읽고 한 번에 쓴다(계정마다 읽으면 분당 읽기 한도를 넘는다). 바꾼 ID 목록을 돌려준다."""
    from gspread.utils import rowcol_to_a1
    from app.core.security import hash_password
    ws = get_users_worksheet()
    if not ws:
        return []
    values = ws.get_all_values()
    hdr = [str(h).strip().lower() for h in values[0]]
    id_col, pw_col = hdr.index("id"), hdr.index("password")
    updates, done = [], []
    for ri, row in enumerate(values[1:], start=2):
        uid = row[id_col] if id_col < len(row) else ""
        if uid in new_passwords:
            updates.append({"range": rowcol_to_a1(ri, pw_col + 1), "values": [[hash_password(new_passwords[uid])]]})
            done.append(uid)
    if updates:
        ws.batch_update(updates, value_input_option="RAW")
        clear_cache("users")
    return done


def set_user_field(user_id: str, header: str, value: str) -> bool:
    """Users 한 칸 쓰기(칸이 없으면 맨 끝에 만든다). 비밀번호 만료일(PwExpires) 해제 등에 쓴다."""
    ws = get_users_worksheet()
    if not ws:
        return False
    headers = ws.row_values(1)
    if header not in headers:
        headers.append(header)
        if ws.col_count < len(headers):
            ws.resize(cols=len(headers))
        ws.update_cell(1, len(headers), header)
    ids = ws.col_values(headers.index("ID") + 1)
    if str(user_id) not in ids:
        return False
    ws.update_cell(ids.index(str(user_id)) + 1, headers.index(header) + 1, value)
    clear_cache("users")
    return True


def update_user_password_cas(user_id: str, expected_stored_password: str, new_plain_password: str) -> bool:
    """
    Best-effort compare-before-write password upgrade for login-time progressive migration.
    Updates password to Argon2id only if fresh read of stored password matches expected_stored_password.
    Minimizes the race window by pre-computing hash and performing a fresh cell read immediately before write.
    Fail-open design: does not raise exceptions, preserves login on failure.
    """
    if not user_id or not new_plain_password:
        return False

    ws = get_users_worksheet()
    if not ws:
        return False

    try:
        # 1. Locate user row and Password column
        records = safe_get_all_records(ws)
        pw_col = 2
        try:
            headers = ws.row_values(1)
            for h_idx, h in enumerate(headers):
                if str(h).strip().lower() == "password":
                    pw_col = h_idx + 1
                    break
        except SheetUnavailable:
            raise
        except Exception:
            pass

        target_row = None
        for idx, r in enumerate(records):
            if str(r.get('ID')) == str(user_id):
                target_row = idx + 2
                break

        if target_row is None:
            return False

        # 2. Pre-compute new Argon2 hash before cell read to minimize race window
        from app.core.security import hash_password
        new_hash = hash_password(str(new_plain_password))

        # 3. Fresh read of specific Password cell immediately before write
        fresh_cell_val = str(ws.cell(target_row, pw_col).value or "")

        # 4. Exact comparison (no stripping or normalization)
        if fresh_cell_val == str(expected_stored_password):
            # 5. Match -> write new Argon2id hash immediately
            ws.update_cell(target_row, pw_col, new_hash)
            clear_cache("users")
            return True
        else:
            # 6. Mismatch -> password was updated concurrently; skip silent migration
            return False

    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.warning(f"Password migration write skipped: {e}")
        else:
            logger.error("Password migration write failed: non-fatal upgrade skipped")
        return False

def update_tierstatus_certification(student_code_or_name: str, cert_count: int):
    """
    TierStatus 시트의 '그림말인증' 열(7번째 컬럼)을 업데이트.
    학생 식별은 코드 또는 이름으로 수행.
    """
    ws = get_student_status_worksheet()
    if not ws:
        return {"error": "Sheet not accessible"}

    try:
        records = safe_get_all_records(ws)
        # 1-indexed column num: 7
        for idx, r in enumerate(records):
            if str(r.get('학생코드')) == str(student_code_or_name) or str(r.get('학생이름')) == str(student_code_or_name):
                row_num = idx + 2 # +2 for header and 0-indexing of enumerate
                ws.update_cell(row_num, 7, cert_count)
                return {"message": f"Updated certification count to {cert_count} for {student_code_or_name}"}
        return {"error": "Student not found in TierStatus"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error updating certification: {e}")
        return {"error": str(e)}

def get_all_users():
    ws = get_users_worksheet()
    if not ws:
        return []

    try:
        records = safe_get_all_records(ws)
        # Don't return passwords (겸임·사용 여부 칸 Roles·AssignedClasses·Active는 함께 준다)
        return [{
            "ID": r.get("ID"),
            "Role": r.get("Role"),
            "LastLogin": r.get("LastLogin"),
            "ClassID": r.get("ClassID"),
            "ClassName": r.get("ClassName"),
            "Name": r.get("Name"),
            "Memo": r.get("Memo"),
            "Roles": r.get("Roles", ""),
            "AssignedClasses": r.get("AssignedClasses", ""),
            "Active": r.get("Active", ""),
            "PwExpires": r.get("PwExpires", ""),
        } for r in records]
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error fetching users: {e}")
        return []


# =============================
# Student Status (Tier Tracking) Worksheet - REDESIGNED
# Columns: 번호, 학급, 학생코드, 재학여부, BeAble코드, 현재Tier, 변경일, 메모
# =============================

# 210 fixed student codes
STUDENT_CODES = [
    "1011", "1012", "1013", "1014", "1021", "1022", "1023", "1024",
    "2111", "2112", "2113", "2114", "2115", "2116", "2121", "2122", "2123", "2124", "2125", "2126",
    "2211", "2212", "2213", "2214", "2215", "2216", "2221", "2222", "2223", "2224", "2225", "2226",
    "2311", "2312", "2313", "2314", "2315", "2316", "2411", "2412", "2413", "2414", "2415", "2416",
    "2421", "2422", "2423", "2424", "2425", "2426", "2511", "2512", "2513", "2514", "2515", "2516",
    "2521", "2522", "2523", "2524", "2525", "2526", "2611", "2612", "2613", "2614", "2615", "2616",
    "2621", "2622", "2623", "2624", "2625", "2626",
    "3111", "3112", "3113", "3114", "3115", "3116", "3121", "3122", "3123", "3124", "3125", "3126",
    "3211", "3212", "3213", "3214", "3215", "3216", "3221", "3222", "3223", "3224", "3225", "3226",
    "3311", "3312", "3313", "3314", "3315", "3316", "3321", "3322", "3323", "3324", "3325", "3326",
    "3401", "3402", "3403", "3404", "3405",
    "4111", "4112", "4113", "4114", "4115", "4116", "4117", "4121", "4122", "4123", "4124", "4125", "4126", "4127",
    "4211", "4212", "4213", "4214", "4215", "4216", "4217", "4221", "4222", "4223", "4224", "4225", "4226", "4227",
    "4311", "4312", "4313", "4314", "4315", "4316", "4317", "4321", "4322", "4323", "4324", "4325", "4326", "4327",
    "4401", "4402", "4403", "4404", "4405",
    "5111", "5112", "5113", "5114", "5115", "5116", "5117", "5121", "5122", "5123", "5124", "5125", "5126", "5127",
    "5131", "5132", "5133", "5134", "5135", "5136", "5137",
    "5211", "5212", "5213", "5214", "5215", "5216", "5217", "5221", "5222", "5223", "5224", "5225", "5226", "5227",
    "5231", "5232", "5233", "5234", "5235", "5236", "5237",
    "6001", "6002", "6003", "6004", "6005", "6006"
]


def code_to_class_name(code: str) -> str:
    """Convert 4-digit student code to class name"""
    if len(code) != 4:
        return ""

    course = code[0]  # 천의 자리: 과정
    grade = code[1]   # 백의 자리: 학년
    cls = code[2]     # 십의 자리: 반

    course_names = {
        "1": "유치원",
        "2": "초등",
        "3": "중학교",
        "4": "고등",
        "5": "전공과",
        "6": "예비"
    }

    # Special cases for visiting classes
    if code[:2] == "34":
        return "중학교 순회학급"
    if code[:2] == "44":
        return "고등 순회학급"
    if code[0] == "6":
        return "예비"

    course_name = course_names.get(course, "")
    return f"{course_name} {grade}학년 {cls}반"

def get_student_status_worksheet():
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return None

    try:
        sheet = open_main_sheet(client)
        try:
            return sheet.worksheet("TierStatus")
        except gspread.WorksheetNotFound:
            logger.info("Creating 'TierStatus' worksheet with 210 students (14 columns)...")
            ws = sheet.add_worksheet(title="TierStatus", rows=220, cols=14)
            # Header row with student name, certification and memo
            all_data = [["번호", "학급", "학생코드", "학생이름", "재학여부", "BeAble코드", "그림말인증", "Tier1", "Tier2(CICO)", "Tier2(SST)", "Tier3", "Tier3+", "변경일", "메모"]]
            for idx, code in enumerate(STUDENT_CODES):
                class_name = code_to_class_name(code)
                # Default: name=code, enrolled=O, beable="", cert=0, T1=O, others=X, date="", memo=""
                all_data.append([idx + 1, class_name, code, code, "O", "", 0, "O", "X", "X", "X", "X", "", ""])
            ws.update(all_data, 'A1')
            return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error accessing TierStatus worksheet: {e}")
        return None


def tier_label(r: dict) -> str:
    """TierStatus 한 행의 O/X 칸에서 가장 높은 지원 단계를 고른다(시트에 'Tier' 칸은 없다)."""
    on = lambda k: str(r.get(k, "")).strip().upper() == "O"
    if on("Tier3+"): return "Tier3+"
    if on("Tier3"): return "Tier3"
    if on("Tier2(CICO)"): return "Tier2(CICO)"
    if on("Tier2(SST)"): return "Tier2(SST)"
    legacy = str(r.get("Tier", r.get("지원단계", ""))).strip()
    return legacy or "Tier1"


def fetch_student_status():
    """Fetch all student tier status records with caching and fallback for duplicate headers"""
    cached = get_cached("svc:tierstatus")
    if cached:
        return cached

    ws = get_student_status_worksheet()
    if not ws:
        return []

    try:
        records = safe_get_all_records(ws)

        # Add row_index for updates
        for idx, record in enumerate(records):
            record['row_index'] = idx + 2  # +2 for header and 1-indexing
            # Ensure student code is string
            if '학생코드' in record:
                record['학생코드'] = str(record['학생코드'])

        set_cached("svc:tierstatus", records)
        return records
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error fetching status: {e}")
        return []


def update_student_tier_unified(code: str, tier_values: dict, enrolled: str = None, beable_code: str = None, memo: str = "", student_name: str = None):
    """
    Unified update: tier status + enrollment + beable code + name in a single batch.
    """
    ws = get_student_status_worksheet()
    if not ws:
        return {"error": "Sheet not accessible"}

    try:
        records = safe_get_all_records(ws)
        today = now_kst().replace(tzinfo=None).strftime("%Y-%m-%d")

        tier_columns = {
            'Tier1': 'H',
            'Tier2(CICO)': 'I',
            'Tier2(SST)': 'J',
            'Tier3': 'K',
            'Tier3+': 'L',
        }

        for idx, r in enumerate(records):
            if str(r.get('학생코드')) == str(code):
                row_num = idx + 2

                # Build batch update
                batch_updates = []

                # Update tier columns
                for tier_name, col_letter in tier_columns.items():
                    if tier_name in tier_values:
                        value = "O" if tier_values[tier_name] in ["O", True, "true", 1] else "X"
                        batch_updates.append({
                            "range": f"{col_letter}{row_num}",
                            "values": [[value]]
                        })

                # Update student name (column 4 / D)
                if student_name is not None:
                    # 실명은 저장하지 않고 별칭만 저장한다(다른 학생과 겹치면 -학생코드 접미사)
                    from app.core.privacy import alias_for, is_anon_code, new_anon_code
                    taken = {str(x.get('학생이름', '')): str(x.get('학생코드')) for x in records if str(x.get('학생코드')) != str(code)}
                    if settings.PRIVACY_MODE == "2027_FULL_ZERO_PII":
                        # 완전 비식별: 이름은 받지 않고 익명코드만(이미 코드가 있으면 그대로)
                        cur = str(r.get('학생이름', '')).strip()
                        from app.core.time import today_kst
                        value = cur if is_anon_code(cur) else new_anon_code(taken, today_kst().year)
                    else:
                        value = alias_for(student_name, str(code), taken)
                    batch_updates.append({"range": f"D{row_num}", "values": [[value]]})

                # Update enrollment (column 5 / E)
                if enrolled is not None:
                    batch_updates.append({
                        "range": f"E{row_num}",
                        "values": [[enrolled]]
                    })

                # Update BeAble code (column 6 / F)
                if beable_code is not None:
                    batch_updates.append({
                        "range": f"F{row_num}",
                        "values": [[beable_code]]
                    })

                # Update 변경일 (column 13 / M)
                batch_updates.append({
                    "range": f"M{row_num}",
                    "values": [[today]]
                })

                # Update 메모 (column 14 / N)
                if memo is not None:
                    batch_updates.append({
                        "range": f"N{row_num}",
                        "values": [[memo]]
                    })

                # Execute batch update
                if batch_updates:
                    ws.batch_update(batch_updates)

                return {"message": f"Student {code} updated successfully", "code": code}

        return {"error": f"Student code {code} not found"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error in unified update: {e}")
        return {"error": str(e)}


def get_beable_code_mapping():
    """Get mapping of BeAble codes to student codes for data analysis"""
    try:
        records = fetch_student_status()
        if not records:
            return {}

        mapping = {}
        for r in records:
            beable = str(r.get('BeAble코드', '')).strip()
            student_code = str(r.get('학생코드', '')).strip()
            enrolled = str(r.get('재학여부', 'O')).strip()

            # Include ALL enrolled students (even if BeAble code is missing)
            if enrolled == 'O':
                # Determine highest tier for this student
                tiers = []
                if r.get('Tier3+') == 'O': tiers.append('Tier3+')
                if r.get('Tier3') == 'O': tiers.append('Tier3')
                if r.get('Tier2(SST)') == 'O': tiers.append('Tier2(SST)')
                if r.get('Tier2(CICO)') == 'O': tiers.append('Tier2(CICO)')
                if r.get('Tier1') == 'O': tiers.append('Tier1')

                # Use BeAble code as key if present, otherwise use student_code
                mapping_key = beable if beable else student_code

                mapping[mapping_key] = {
                    'student_code': student_code,
                    'student_name': str(r.get('학생이름', student_code)).strip(),
                    'class': r.get('학급', ''),
                    'tiers': tiers,
                    'tier1': r.get('Tier1', 'O'),
                    'tier2_cico': r.get('Tier2(CICO)', 'X'),
                    'tier2_sst': r.get('Tier2(SST)', 'X'),
                    'tier3': r.get('Tier3', 'X'),
                    'tier3_plus': r.get('Tier3+', 'X')
                }
        return mapping
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting BeAble mapping: {e}")
        return {}


def get_enrolled_student_count():
    """Get count of enrolled students (재학여부 = O)"""
    try:
        records = fetch_student_status()
        return sum(1 for r in records if str(r.get('재학여부', 'O')).strip() == 'O')
    except SheetUnavailable:
        raise
    except Exception as e:
        return 0


# =============================
# CICO Daily Tracking Worksheet
# =============================


def update_user_role(user_id: str, new_role: str, new_class: str = "", name: str = "", memo: str = ""):
    """Update user role, class, name, and memo in Users sheet"""
    client = get_sheets_client()
    if not client: return {"error": "Sheet not available"}
    if not current_sheet_url():
        return {"error": "Sheet not available"}

    try:
        sh = open_main_sheet(client)
        ws = sh.worksheet("Users")

        cell = ws.find(user_id, in_column=1) # Assume ID is col 1
        if not cell:
            return {"error": "User not found"}

        # Headers: ID, Password, Role, ClassID, ClassName, Name, Phone, Email, LastLogin, Memo
        headers = ws.row_values(1)

        def get_col_index(header_name):
            try:
                return headers.index(header_name) + 1
            except ValueError:
                # If header missing and we trying to update Memo, maybe add it?
                # For now, just return None
                return None

        # Update Role
        role_col = get_col_index("Role")
        if role_col: ws.update_cell(cell.row, role_col, new_role)

        # Update ClassID
        class_id_col = get_col_index("ClassID")
        if class_id_col: ws.update_cell(cell.row, class_id_col, new_class)

        # Update ClassName
        class_name_col = get_col_index("ClassName")
        if class_name_col: ws.update_cell(cell.row, class_name_col, new_class + "반" if new_class else "")

        # Update Name
        if name:
            name_col = get_col_index("Name")
            if name_col: ws.update_cell(cell.row, name_col, name)

        # Update Memo
        if memo:
            memo_col = get_col_index("Memo")
            if not memo_col:
                # Add Memo column if missing
                ws.update_cell(1, len(headers) + 1, "Memo")
                memo_col = len(headers) + 1
            ws.update_cell(cell.row, memo_col, memo)

        clear_cache("users")
        return {"message": f"User {user_id} updated"}
    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.error(f"Error updating user: {e}")
        else:
            logger.error("Error updating user")
        return {"error": str(e)}


# =============================
# Meeting Notes Worksheet
# =============================
def get_meeting_notes_worksheet():
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return None

    try:
        sheet = _with_retry(lambda: open_main_sheet(client))
        try:
            return _with_retry(lambda: sheet.worksheet("MeetingNotes"), stop_on=(gspread.WorksheetNotFound,))
        except gspread.WorksheetNotFound:
            logger.info("Creating 'MeetingNotes' worksheet...")
            ws = sheet.add_worksheet(title="MeetingNotes", rows=500, cols=9)
            # Headers including StudentCode and UUID
            ws.append_row(["Date", "MeetingType", "Content", "Author", "CreatedAt", "StudentCode", "PeriodStart", "PeriodEnd", "UUID"])
            return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error accessing MeetingNotes worksheet: {e}")
        return None

def fetch_meeting_notes(meeting_type: str = None, student_code: str = None):
    raw_cache_key = "sheet:meeting_notes:raw"
    records = get_cached(raw_cache_key, ttl=120)

    if records is None:
        ws = get_meeting_notes_worksheet()
        if not ws:
            return []
        try:
            records = safe_get_all_records(ws)
            if records is not None:
                set_cached(raw_cache_key, records)
        except SheetUnavailable:
            raise
        except Exception as e:
            logger.error(f"Error fetching meeting notes: {e}")
            return []

    try:
        valid_records = []

        # Clean student code for filtering if provided
        clean_target_code = str(student_code).strip() if student_code else None

        for r in records:
            # Filter by meeting_type if provided
            if meeting_type and str(r.get('MeetingType')).strip() != str(meeting_type).strip():
                continue
            # Filter by student_code if provided (handle partial matches or name-based if code missing)
            if clean_target_code:
                row_code = str(r.get('StudentCode', '')).strip()
                if row_code != clean_target_code:
                    continue

            uid = r.get('UUID')
            if not uid:
                uid = r.get('CreatedAt') or str(r.get('Date')) # Fallback for legacy

            valid_records.append({
                "id": uid,
                "date": r.get('Date'),
                "meeting_type": r.get('MeetingType'),
                "content": r.get('Content'),
                "author": r.get('Author'),
                "created_at": r.get('CreatedAt') or r.get('Date'),
                "student_code": str(r.get('StudentCode', '')),
                "period_start": r.get('PeriodStart', ''),
                "period_end": r.get('PeriodEnd', ''),
                "uuid": uid
            })

        # Sort descending by CreatedAt
        try:
            valid_records.sort(key=lambda x: x['created_at'], reverse=True)
        except:
            pass
        return valid_records
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error filtering meeting notes: {e}")
        return []

def add_meeting_note(data: dict):
    ws = get_meeting_notes_worksheet()
    if not ws:
        return {"error": "Sheet not accessible"}

    try:
        created_at = now_kst().replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")

        import uuid
        note_uuid = str(uuid.uuid4())

        row = [
            data.get('date', now_kst().replace(tzinfo=None).strftime("%Y-%m-%d")),
            data.get('meeting_type', 'tier1'),
            data.get('content', ''),
            data.get('author', ''),
            created_at,
            data.get('student_code', ''),
            data.get('period_start', ''),
            data.get('period_end', ''),
            note_uuid
        ]
        if settings.ENVIRONMENT.lower() != "production":
            logger.debug(f"Appending meeting note: {row}")
            logger.debug("Meeting note added successfully")
        else:
            logger.info("Meeting note added successfully")
        ws.append_row(row)
        clear_cache("meeting_notes") # Invalidate cache
        return {"message": "Meeting note added", "created_at": created_at, "uuid": note_uuid}
    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.error(f"Error adding meeting note: {e}")
        else:
            logger.error("Error adding meeting note")
        return {"error": str(e)}

def update_meeting_note(note_id: str, content: str):
    """Update a meeting note content by its UUID or CreatedAt (fallback)"""
    ws = get_meeting_notes_worksheet()
    if not ws:
        return {"error": "Sheet not accessible"}

    try:
        records = safe_get_all_records(ws)
        row_idx = -1

        # Search for note_id in UUID or ID/CreatedAt (legacy)
        for i, r in enumerate(records):
            # Column 9 is UUID, Column 5 is CreatedAt
            if str(r.get('UUID', '')).strip() == str(note_id).strip() or \
               str(r.get('id', '')).strip() == str(note_id).strip() or \
               str(r.get('CreatedAt', '')).strip() == str(note_id).strip():
                row_idx = i + 2 # +2 for header offset
                break

        if row_idx == -1:
            return {"error": f"Note not found with ID: {note_id}"}

        # Update content (Column 3)
        ws.update_cell(row_idx, 3, content)
        clear_cache("meeting_notes")
        return {"message": "Note updated"}
    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.error(f"Error updating meeting note: {e}")
        else:
            logger.error("Error updating meeting note")
        return {"error": str(e)}

def delete_meeting_note(note_id: str):
    """Delete a meeting note by its UUID or CreatedAt (fallback)"""
    ws = get_meeting_notes_worksheet()
    if not ws:
        return {"error": "Sheet not accessible"}

    try:
        records = safe_get_all_records(ws)
        row_idx = -1

        for i, r in enumerate(records):
            if str(r.get('UUID', '')).strip() == str(note_id).strip() or \
               str(r.get('id', '')).strip() == str(note_id).strip() or \
               str(r.get('CreatedAt', '')).strip() == str(note_id).strip():
                row_idx = i + 2
                break

        if row_idx == -1:
            return {"error": f"Note not found with ID: {note_id}"}

        ws.delete_rows(row_idx)
        clear_cache("meeting_notes")
        return {"message": "Note deleted"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error deleting meeting note: {e}")
        return {"error": str(e)}


# =============================
# CICO Monthly Grid APIs
# =============================

def set_default_holidays(ws):
    """Populate default Korean holidays (2025-2026)"""
    default_holidays = [
        ["2025-01-01", "신정"],
        ["2025-01-28", "설날 연휴"], ["2025-01-29", "설날"], ["2025-01-30", "설날 연휴"],
        ["2025-03-01", "삼일절"], ["2025-03-03", "대체공휴일(삼일절)"],
        ["2025-05-05", "어린이날"], ["2025-05-06", "대체공휴일(어린이날)"],
        ["2025-06-06", "현충일"],
        ["2025-08-15", "광복절"],
        ["2025-10-03", "개천절"],
        ["2025-10-05", "추석 연휴"], ["2025-10-06", "추석"], ["2025-10-07", "추석 연휴"], ["2025-10-08", "대체공휴일(추석)"],
        ["2025-10-09", "한글날"],
        ["2025-12-25", "성탄절"],

        ["2026-01-01", "신정"],
        ["2026-02-16", "설날 연휴"], ["2026-02-17", "설날"], ["2026-02-18", "설날 연휴"],
        ["2026-03-01", "삼일절"], ["2026-03-02", "대체공휴일(삼일절)"],
        ["2026-05-05", "어린이날"], ["2026-05-24", "석가탄신일"], ["2026-05-25", "대체공휴일(석가탄신일)"],
        ["2026-06-06", "현충일"],
        ["2026-08-15", "광복절"],
        ["2026-09-24", "추석 연휴"], ["2026-09-25", "추석"], ["2026-09-26", "추석 연휴"], ["2026-09-28", "대체공휴일(추석)"],
        ["2026-10-03", "개천절"],
        ["2026-10-09", "한글날"],
        ["2026-12-25", "성탄절"]
    ]
    # Check if empty (excluding header)
    if len(ws.col_values(1)) <= 2:
        logger.info("Populating default holidays...")
        for h in default_holidays:
            ws.append_row(h + ["자동생성"])


def get_holidays_from_config():
    """Get holidays list from '날짜 관리' sheet (fallback to '설정(Config)') with caching."""
    cached = get_cached("config:holidays", ttl=3600)
    if cached is not None:
        return cached

    client = get_sheets_client()
    if not client: return []
    if not current_sheet_url():
        return []
    try:
        sheet = open_main_sheet(client)

        # Try '날짜 관리' sheet first
        config_ws = None
        try:
            config_ws = sheet.worksheet("날짜 관리")
        except gspread.WorksheetNotFound:
            # Create '날짜 관리' sheet with instructions
            try:
                config_ws = sheet.add_worksheet(title="날짜 관리", rows=100, cols=3)
                config_ws.update('A1', [
                    ["공휴일 날짜 (YYYY-MM-DD)", "공휴일 이름", "비고"],
                    ["※ 아래에 공휴일을 입력하세요", "", ""],
                ])
                logger.info("Created '날짜 관리' sheet")
                set_default_holidays(config_ws) # Populate defaults
            except SheetUnavailable:
                raise
            except Exception as create_err:
                logger.error(f"Error creating 날짜 관리 sheet: {create_err}")
                # Fallback to 설정(Config)
                try:
                    config_ws = sheet.worksheet("설정(Config)")
                except gspread.WorksheetNotFound:
                    return []

        if not config_ws:
            return []

        # Ensure defaults if empty
        set_default_holidays(config_ws)

        raw = config_ws.col_values(1)  # Column A = holiday dates
        holidays = []
        for val in raw[2:]:  # Skip header rows
            val = str(val).strip()
            if val and not val.startswith("※"):
                holidays.append(val)
        if holidays:
            set_cached("config:holidays", holidays)
        return holidays
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting holidays: {e}")
        return []


def get_business_days(year: int, month: int, holidays: list = None):
    """Get list of business day strings (MM-DD) for a given month, excluding weekends and holidays."""
    import datetime
    if holidays is None:
        holidays = []

    # Normalize holidays — only use full YYYY-MM-DD matching to prevent cross-year bleeding
    holiday_set = set()
    for h in holidays:
        h = h.strip()
        if len(h) == 10:  # YYYY-MM-DD — exact match
            holiday_set.add(h)
        elif len(h) == 5:  # MM-DD — assume current year
            holiday_set.add(f"{year}-{h}")

    dates = []

    try:
        d = datetime.date(year, month, 1)
    except ValueError:
        return []

    while d.month == month:
        day_of_week = d.weekday()  # 0=Mon, 5=Sat, 6=Sun
        date_str = d.strftime("%Y-%m-%d")
        short_date = d.strftime("%m-%d")

        if day_of_week < 5 and date_str not in holiday_set:
            dates.append(short_date)

        d += datetime.timedelta(days=1)

    return dates


# CICO 의사결정 기준(단일 출처). 화면 카드·AI 판정·AI 프롬프트·운영 기준(protocol) 화면이 이 값을 따른다.
# 바꾸면 frontend cico/page.tsx RATE_THRESHOLDS와 protocol/page.tsx 문구도 함께 바꾼다
# (tests/test_cico_rule_alignment.py가 어긋남을 잡는다).
CICO_MID_RATE = 50       # 이 수행률 미만이면 Tier3 상향 검토, 이상~목표 미만이면 CICO 수정 검토
CICO_DEFAULT_GOAL = 80   # 목표 달성 기준이 비어 있을 때 기본값(%)


def _calculate_cico_rate(student: dict) -> dict:
    """
    Calculate 수행/발생률 and 달성여부 from daily input data.
    Supports multiple scale types: O/X, 0/1/2점, 0~5, 0~7교시, 회/분.
    Handles both 증가(increase) and 감소(decrease) target behaviors.
    """
    days = student.get("days", {})
    scale = student.get("척도", "O/X(발생)")
    behavior_type = student.get("목표행동 유형", "증가 목표행동")
    goal_criteria = student.get("목표 달성 기준", "80% 이상")
    baseline = student.get("입력 기준", 0) # Baseline (v3 I column)

    # Collect non-empty day values
    filled_values = []
    periods = student.get("periods") if student.get("기록방식") == "분포도" else None
    if periods is not None:
        # 분포도기록지: 하루 칸 대신 그날 기록한 교시마다 O/X 한 개씩 센다
        scale = "O/X(발생)"
        recorded_days = 0
        for day_label in days:
            vals = [str(v).strip() for v in (periods.get(day_label) or {}).values() if str(v).strip() in ("O", "X")]
            filled_values += vals
            recorded_days += 1 if vals else 0
    else:
        # In v3, days might be "1회차", "2회차" ... or legacy dates if mixed
        for day_label, val in days.items():
            val = str(val).strip()
            if val and val not in ["", "-", "·"]:
                filled_values.append(val)

    if not filled_values:
        return {"rate_str": "", "achieved": "", "rate_num": None, "input_days": 0, "total_days": len(days)}

    input_days = recorded_days if periods is not None else len(filled_values)
    total_days = len(days)

    # Calculate rate based on scale type
    rate_num = None

    # Helper to clean numeric strings
    def clean_num(v):
        try:
            return float(str(v).replace("점", "").replace("회", "").replace("분", "").strip())
        except (ValueError, TypeError):
            return 0.0

    if scale == "O/X(발생)":
        o_count = sum(1 for v in filled_values if str(v).upper() == "O")
        total = len(filled_values)
        if total > 0:
            rate_num = (o_count / total) * 100

    elif scale == "0점/1점/2점":
        total_score = sum(clean_num(v) for v in filled_values)
        count = len(filled_values)
        if count > 0:
            max_possible = count * 2
            rate_num = (total_score / max_possible) * 100

    elif scale == "0~5":
        total_score = sum(clean_num(v) for v in filled_values)
        count = len(filled_values)
        if count > 0:
            max_possible = count * 5
            rate_num = (total_score / max_possible) * 100

    elif scale == "0~7교시":
        total_score = sum(clean_num(v) for v in filled_values)
        count = len(filled_values)
        if count > 0:
            max_possible = count * 7
            rate_num = (total_score / max_possible) * 100

    elif scale == "1~100회" or scale == "1~100분":
        total_score = sum(clean_num(v) for v in filled_values)
        count = len(filled_values)
        if count > 0:
            avg_val = total_score / count
            if behavior_type == "감소 목표행동":
                # Use Baseline from I column
                try:
                    bl_val = float(str(baseline).replace("회", "").replace("분", "").strip())
                except (ValueError, TypeError):
                    bl_val = 100.0 # Fallback

                if bl_val > 0:
                    rate_num = (avg_val / bl_val) * 100
                else:
                    rate_num = avg_val # Fallback
            else:
                # Increase: base is 100
                rate_num = (avg_val / 100) * 100

    else:
        # Fallback
        total_score = sum(clean_num(v) for v in filled_values)
        count = len(filled_values)
        if count > 0:
            rate_num = (total_score / count)

    # Normalize to "attainment" semantics: rate_num must always mean "how well
    # the goal is being met" (higher = better), regardless of whether the
    # target behavior is to increase or decrease. The branches above (O/X
    # occurrence rate, score/max, avg/baseline) compute a raw occurrence or
    # intensity ratio for 감소 목표행동, where LOWER is actually better
    # (e.g. X/미발생 recorded every day = 0% occurrence = perfect
    # performance) - invert it here so e.g. an all-X month reads as 100%,
    # not 0%.
    if rate_num is not None and behavior_type == "감소 목표행동":
        rate_num = max(0.0, min(100.0, 100 - rate_num))

    # Format rate string
    if rate_num is not None:
        rate_str = f"{round(rate_num)}%"
    else:
        rate_str = ""

    # Determine achievement (달성 여부). rate_num is now always attainment
    # (higher = better), so translate the goal criteria to the same scale:
    # "10% 이하" (occurrence must stay under 10%) becomes an equivalent
    # "90% 이상" attainment threshold.
    achieved = ""
    if rate_num is not None and goal_criteria:
        try:
            goal_str = goal_criteria.replace("%", "").replace("이상", "").replace("이하", "").strip()
            goal_val = float(goal_str)
            effective_goal = (100 - goal_val) if "이하" in goal_criteria else goal_val
            achieved = "O" if rate_num >= effective_goal else "X"
        except (ValueError, TypeError):
            achieved = ""

    return {
        "rate_str": rate_str,
        "achieved": achieved,
        "rate_num": round(rate_num, 1) if rate_num is not None else None,
        "input_days": input_days,
        "total_days": total_days
    }


def create_monthly_cico_sheet(year: int, month: int):
    """
    Create a new monthly CICO sheet with dropdowns and student data from TierStatus.
    """
    client = get_sheets_client()
    if not client: return {"error": "Sheet not available"}
    if not current_sheet_url():
        return {"error": "Sheet not available"}

    if not client: return {"error": "Sheet not available"}
    try:
        sheet = open_main_sheet(client)
        month_name = f"{month}월"

        from app.adapters.sheets.cico_store import open_store, school_year
        sy = school_year()
        store = open_store(sheet)
        existing = store.month_rows(sy, month)

        # 1. Fetch CICO Students (Tier2(CICO) == 'O')
        status_records = fetch_student_status()
        cico_students = [s for s in status_records if s.get('Tier2(CICO)') == 'O']
        # 이미 있는 달이면 Tier현황에서 새로 CICO가 된 학생만 덧붙인다(기존 줄·기록은 그대로)
        have = {str(r.get("학생코드", "")).strip() for r in existing}
        cico_students = [s for s in cico_students if str(s.get("학생코드", "")).strip() not in have]
        if existing and not cico_students:
            return {"message": f"{month_name} CICO에 빠진 학생이 없습니다.", "exists": True, "added": 0}

        if not cico_students:
            return {"error": "No students marked for CICO in TierStatus."}

        # 2. Prepare Rows (CICO v3 Layout)
        # 1: 번호, 2: 학급, 3: 학생명(코드), 4: Tier2, 5: Tier3, 6: 목표행동, 7: 목표행동 유형, 8: 척도, 9: 입력 기준, 10: 목표 달성 기준
        fixed_headers = ["번호", "학급", "학생명(코드)", "Tier2", "Tier3", "목표행동", "목표행동 유형", "척도", "입력 기준(베이스라인)", "목표 달성 기준"]

        # One session column per real school day (MM-DD), sized exactly to the month's
        # business days — no padding/filler columns. Dates come from '날짜 관리' sheet
        # holidays via get_business_days (weekdays minus holidays), so a vacation
        # period entered there is excluded automatically.
        holidays = get_holidays_from_config()
        business_days = get_business_days(year, month, holidays)
        session_headers = list(business_days) if business_days else [f"{i}회차" for i in range(1, 21)]

        # 36~41: Stats and others
        tail_headers = ["수행/발생률", "목표 달성 여부", "교사메모", "입력자", "팀 협의 내용", "차월 대상여부"]

        headers = fixed_headers + session_headers + tail_headers

        rows = [headers]

        start = max([int(r.get("번호") or 0) for r in existing if str(r.get("번호", "")).isdigit()] + [0])
        for idx, s in enumerate(cico_students, start + 1):
            name_code = f"{s.get('학생이름', '')}({s.get('학생코드', '')})"
            row = [
                idx, # 번호
                s.get('학급', ''),
                name_code,
                "O", # Tier2
                "X", # Tier3 Default
                "",  # 목표행동
                "증가 목표행동", # 유형
                "O/X(발생)", # 척도
                "", # 입력 기준 (Baseline)
                "80% 이상", # 목표 달성 기준
            ]
            row += [""] * len(session_headers)

            # stats + others
            row += ["-", "-", "", "", "", ""]
            rows.append(row)

        # 3. CICO_설정에 이 달 학생 줄을, CICO_달력에 기록일을 만든다(월별 탭을 새로 만들지 않음)
        set_rows = []
        for r in rows[1:]:
            s = cico_students[int(r[0]) - start - 1]
            set_rows.append({
                "학년도": sy, "월": month, "번호": r[0], "학급": r[1], "학생코드": s.get("학생코드", ""),
                "학생명": s.get("학생이름", ""), "Tier2": r[3], "Tier3": r[4], "목표행동": r[5],
                "목표": 1, "목표행동 유형": r[6], "척도": r[7], "입력 기준(베이스라인)": r[8], "목표 달성 기준": r[9],
                "수행/발생률": "-", "목표 달성 여부": "-",
            })
        store.add_month(sy, month, set_rows, list(business_days) if business_days else [])
        invalidate_cache(f"sheet:cico:raw:{now_kst().year}:{month:02d}")

        codes = [str(s.get("학생코드", "")).strip() for s in cico_students]
        if existing:
            return {"message": f"{month_name} CICO에 {len(cico_students)}명을 추가했습니다.", "exists": True, "added": len(cico_students), "codes": codes}
        return {"message": f"Created sheet '{month_name}' with {len(cico_students)} students.", "added": len(cico_students), "codes": codes}

    except SheetUnavailable:
        raise
    except Exception as e:
        logger.warning("처리 중 오류(무시하고 계속)", exc_info=True)
        return {"error": str(e)}


def find_col_fuzzy(headers: Union[list, dict], candidates: list) -> int:
    """Find column index (0-based) matching any of the candidates (case-insensitive)"""
    if isinstance(headers, dict):
        # Handle dict case if records were fetched as dicts
        headers_list = list(headers.keys())
    else:
        headers_list = headers

    # Normalize headers
    norm_headers = [str(h).strip().lower().replace(" ", "") for h in headers_list]

    for c in candidates:
        norm_c = c.strip().lower().replace(" ", "")
        try:
            return norm_headers.index(norm_c)
        except ValueError:
            continue

    # Try partial match for some keywords
    for idx, h in enumerate(norm_headers):
        for c in candidates:
            norm_c = c.strip().lower().replace(" ", "")
            if len(norm_c) > 2 and norm_c in h:
                return idx

    return -1


def get_worksheet_fuzzy(sheet, name):
    """
    Find a worksheet by name, trying multiple variants.
    e.g., if name is "3월", tries "3월", "3", "03", "3 Month".
    """
    import gspread
    from app.adapters.sheets.cico_store import is_month_title, open_store, MonthSheet, school_year
    month = is_month_title(name)
    if month:
        # CICO 월별 자료는 CICO_설정·CICO_기록 표에서 월별 탭 모양으로 만들어 준다(2026-11-01)
        store = open_store(sheet)
        return MonthSheet(store, month) if store.has_month(school_year(), month) else None
    try:
        return sheet.worksheet(name)
    except gspread.WorksheetNotFound:
        pass

    # Try variants
    clean_name = str(name).replace("월", "").strip()
    try:
        month_int = int(clean_name)
        variants = [clean_name, str(month_int), f"{month_int:02d}", f"{month_int}월", f"{month_int} Month"]
    except ValueError:
        variants = [clean_name]

    all_ws = sheet.worksheets()
    ws_names = {ws.title: ws for ws in all_ws}

    for v in variants:
        if v in ws_names:
            return ws_names[v]

    # Last resort: partially match
    for title, ws in ws_names.items():
        if clean_name in title:
            return ws

    return None


def list_cico_targets(month: int) -> Dict[str, Any]:
    """CICO 관리 탭: 이 달 대상자(목표 줄) 전체. 해제된 줄(Tier2≠O)도 함께 돌려준다."""
    from app.adapters.sheets.cico_store import open_store, school_year, full_date
    sy = school_year()
    store = open_store(open_main_sheet())
    rows = store.month_rows(sy, month)
    counts: Dict[tuple, int] = {}
    for (date, code, goal, _p), r in store.record_map(sy).items():
        if len(date) == 10 and int(date[5:7]) == month and r.get("값", "") != "":
            counts[(code, goal)] = counts.get((code, goal), 0) + 1
    # 대시보드용: 학년도 각 달의 대상(Tier2=O) 학생코드 — 신규·종료·추이를 화면에서 센다
    history: Dict[str, List[str]] = {}
    names: Dict[str, Dict[str, str]] = {}
    for r in store.settings.rows():
        if r.get("학년도") == str(sy) and str(r.get("Tier2", "")).strip().upper() == "O" and r.get("학생코드"):
            history.setdefault(str(r.get("월")), []).append(r["학생코드"])
            names[r["학생코드"]] = {"name": r.get("학생명", ""), "class": r.get("학급", "")}
    return {
        "month": month,
        "exists": store.has_month(sy, month),
        "history": history,
        "names": names,
        "targets": [{
            "set_row": r["_row"],
            "row": i,  # CICO 기록 탭의 행 번호와 같다
            "code": r.get("학생코드", ""),
            "name": r.get("학생명", ""),
            "class": r.get("학급", ""),
            "goal": r.get("목표", "") or "1",
            "target_behavior": r.get("목표행동", ""),
            "active": str(r.get("Tier2", "")).strip().upper() == "O",
            "record_count": counts.get((r.get("학생코드", ""), r.get("목표", "") or "1"), 0),
        } for i, r in enumerate(rows, start=2)],
    }


def add_cico_target(year: int, month: int, student_code: str) -> Dict[str, Any]:
    """학생 한 명을 이 달 CICO 대상에 넣는다. 이미 있으면 목표를 하나 더(목표 순번+1) 만든다."""
    from app.adapters.sheets.cico_store import open_store, school_year
    code = str(student_code).strip()
    student = next((s for s in fetch_student_status() if str(s.get("학생코드", "")).strip() == code), None)
    if not student:
        return {"error": f"학생코드 {code}를 Tier현황에서 찾을 수 없습니다."}
    sy = school_year()
    store = open_store(open_main_sheet())
    existing = store.month_rows(sy, month)
    goals = [int(r.get("목표") or 1) for r in existing if r.get("학생코드") == code and str(r.get("목표") or "1").isdigit()]
    number = max([int(r.get("번호") or 0) for r in existing if str(r.get("번호", "")).isdigit()] + [0]) + 1
    dates = [] if store.month_dates(sy, month) else get_business_days(year, month, get_holidays_from_config())
    store.add_month(sy, month, [{
        "학년도": sy, "월": month, "번호": number, "학급": student.get("학급", ""), "학생코드": code,
        "학생명": mask_name(student.get("학생이름", "")), "목표": max(goals + [0]) + 1, "Tier2": "O", "Tier3": "X",
        "목표행동": "", "목표행동 유형": "증가 목표행동", "척도": "O/X(발생)", "입력 기준(베이스라인)": "",
        "목표 달성 기준": "80% 이상", "수행/발생률": "-", "목표 달성 여부": "-",
    }], list(dates))
    _invalidate_cico_caches()
    return {"message": f"{month}월 CICO에 추가했습니다.", "goal": max(goals + [0]) + 1}


# 지난달에서 그대로 옮기는 목표 설정 칸(기록·수행률·메모는 옮기지 않는다)
CICO_COPY_FIELDS = ["학급", "학생명", "Tier3", "목표행동", "목표행동 유형", "척도", "기록방식",
                    "입력 기준(베이스라인)", "목표 달성 기준"]


def copy_prev_month_targets(year: int, month: int) -> Dict[str, Any]:
    """지난달 대상자(Tier2=O, 차월 대상여부≠X)를 목표 설정까지 이 달로 가져온다.

    이 달에 없는 학생은 목표 줄을 모두 새로 붙인다. 이 달에 이미 있는 학생은 목표행동이 빈 줄
    (명단 맞추기로 생긴 줄)만 채운다(그 학생 줄이 모두 비었을 때만) — 교사가 달마다 목표 문구를 고치므로 문구가 다르다고 새 목표를
    덧붙이면 같은 목표가 두 줄이 된다.
    """
    from app.adapters.sheets.cico_store import open_store, school_year
    if month == 3:
        return {"error": "3월은 학년도 첫 달이라 가져올 지난달이 없습니다."}
    prev_month = 12 if month == 1 else month - 1
    sy = school_year()
    store = open_store(open_main_sheet())
    prev = [r for r in store.month_rows(sy, prev_month)
            if str(r.get("Tier2", "")).strip().upper() == "O" and str(r.get("차월 대상여부", "")).strip().upper() != "X"]
    if not prev:
        return {"error": f"{prev_month}월 CICO 대상자가 없습니다."}
    cur = store.month_rows(sy, month)
    number = max([int(r.get("번호") or 0) for r in cur if str(r.get("번호", "")).isdigit()] + [0])
    goals: Dict[str, int] = {}
    for r in cur:
        g = str(r.get("목표") or "1")
        goals[r.get("학생코드", "")] = max(goals.get(r.get("학생코드", ""), 0), int(g) if g.isdigit() else 1)
    present = {r.get("학생코드", "") for r in cur}
    blank = {}  # 학생코드 → 이 달 줄이 모두 목표행동 빈칸인 학생의 줄들(하나라도 채워졌으면 손대지 않음)
    for r in cur:
        blank.setdefault(r.get("학생코드", ""), []).append(r)
    blank = {c: rs for c, rs in blank.items() if all(not str(r.get("목표행동", "")).strip() for r in rs)}

    fills, appends, skipped = [], [], 0
    for p in prev:
        code = p.get("학생코드", "")
        if code in present and not blank.get(code):
            skipped += 1
            continue
        if blank.get(code):
            r = blank[code].pop(0)
            fills += [(r["_row"], f, p.get(f, "")) for f in CICO_COPY_FIELDS if f not in ("학급", "학생명")]
            fills.append((r["_row"], "Tier2", "O"))
            continue
        number += 1
        goals[code] = goals.get(code, 0) + 1
        appends.append({**{f: p.get(f, "") for f in CICO_COPY_FIELDS}, "학생명": mask_name(p.get("학생명", "")),
                        "학년도": sy, "월": month, "번호": number, "학생코드": code, "목표": goals[code],
                        "Tier2": "O", "수행/발생률": "-", "목표 달성 여부": "-"})
    if fills:
        store.update_settings(fills)
    dates = [] if store.month_dates(sy, month) else get_business_days(year, month, get_holidays_from_config())
    if appends or dates:
        store.add_month(sy, month, appends, list(dates))
    _invalidate_cico_caches()
    filled = len({r for r, _, _ in fills})
    return {"message": f"{prev_month}월에서 {len(appends) + filled}줄을 가져왔습니다(새 줄 {len(appends)}, 빈 목표 채움 {filled}, 이미 있음 {skipped}).",
            "added": len(appends), "filled": filled, "skipped": skipped,
            "codes": sorted({a["학생코드"] for a in appends} | {next(r.get("학생코드") for r in cur if r["_row"] == row) for row, _, _ in fills})}


def set_cico_target_active(month: int, set_row: int, active: bool) -> Dict[str, Any]:
    """대상 해제·복원. 줄과 기록은 지우지 않고 Tier2만 X/O로 바꾼다(기록 탭·분석에서 빠진다)."""
    from app.adapters.sheets.cico_store import open_store, school_year
    store = open_store(open_main_sheet())
    row = next((r for r in store.month_rows(school_year(), month) if r["_row"] == set_row), None)
    if not row:
        return {"error": "이 달의 CICO 줄이 아닙니다."}
    store.update_settings([(set_row, "Tier2", "O" if active else "X")])
    _invalidate_cico_caches()
    return {"message": "복원했습니다." if active else "대상에서 뺐습니다.", "code": row.get("학생코드", "")}


def _invalidate_cico_caches():
    # 월별 원본·리포트(지난달은 1시간 캐시)·일일 요약을 모두 비운다. 대상자 변경은 드물다.
    invalidate_cache("sheet:cico:")
    clear_cache("daily_cico")


def get_cico_raw_sheet_values(month: int) -> List[List[Any]]:
    """
    Fetch raw values from a monthly CICO sheet with cache-aware behavior.
    Cache key: sheet:cico:raw:{year}:{month:02d}
    TTL: 60s for current/future month, 3600s for completed past months (KST).
    """
    kst_now = now_kst()
    target_year = kst_now.year
    cache_key = f"sheet:cico:raw:{target_year}:{month:02d}"

    if month == kst_now.month:
        ttl = 60
    elif month < kst_now.month:
        ttl = 3600
    else:
        ttl = 60

    cached = get_cached(cache_key, ttl=ttl)
    if cached is not None:
        return cached

    client = get_sheets_client()
    if not client or not current_sheet_url():
        return []

    try:
        sheet = open_main_sheet(client)
        month_name = f"{month}월"
        ws = get_worksheet_fuzzy(sheet, month_name)
        if not ws:
            return []
        all_values = safe_get_all_values(ws)
        if all_values:
            set_cached(cache_key, all_values)
        return all_values
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error fetching raw CICO values for {month}월: {e}")
        return []


def get_monthly_cico_data(month: int):
    """
    Get all student data from a monthly sheet for the CICO grid view.
    Returns structured data with headers, students, and day columns.
    Cache key: sheet:cico:{year}:{month:02d}
    TTL: 60s for current month, 3600s for completed past months (KST).
    """
    kst_now = now_kst()
    target_year = kst_now.year
    cache_key = f"sheet:cico:{target_year}:{month:02d}"

    if month == kst_now.month:
        ttl = 60
    elif month < kst_now.month:
        ttl = 3600
    else:
        ttl = 60

    cached = get_cached(cache_key, ttl=ttl)
    if cached is not None:
        return cached

    col_map = {}
    month_name = f"{month}월"
    all_values = get_cico_raw_sheet_values(month)
    if not all_values:
        client = get_sheets_client()
        if not client or not current_sheet_url():
            return {"error": "Sheet not accessible"}
        try:
            sheet = open_main_sheet(client)
            ws = get_worksheet_fuzzy(sheet, month_name)
            if not ws:
                return {"error": f"'{month_name}' 시트가 없습니다."}
        except SheetUnavailable:
            raise
        except Exception:
            logger.warning("처리 중 오류(무시하고 계속)", exc_info=True)
            return {"error": f"'{month_name}' 시트를 찾는 중 오류 발생"}
        return {"error": "Empty sheet"}

    try:
        headers = all_values[0]

        # Find key column indices
        synonyms = {
            "번호": ["번호", "No", "연번"],
            "학급": ["학급", "Class", "반", "Grade"],
            "학생명": ["학생명", "Name", "이름", "학생"],
            "학생코드": ["학생코드", "Code", "코드", "ID", "StudentCode"],
            "Tier2": ["Tier2", "Tier2(CICO)", "대상자", "CICO", "대상", "T2"],
            "Tier3": ["Tier3", "T3", "BIP", "개별화"],
            "목표행동": ["목표행동", "TargetBehavior", "Behavior", "목표"],
            "목표행동 유형": ["목표행동유형", "목표행동 유형", "유형", "Type"],
            "척도": ["척도", "Scale", "점수기준"],
            "입력 기준": ["입력기준", "입력 기준", "Criteria", "베이스라인", "Baseline"],
            "목표 달성 기준": ["목표달성기준", "목표 달성 기준", "Goal", "기준", "Criterion"],
            "수행/발생률": ["수행/발생률", "수행률", "발생률", "성취율", "Rate", "Performance"],
            "목표 달성 여부": ["목표달성여부", "목표 달성 여부", "달성여부", "성공여부", "Achieved", "Result"],
            "교사메모": ["교사메모", "Memo", "비고"],
            "입력자": ["입력자", "Writer", "Author"],
            "팀 협의 내용": ["팀협의내용", "협의내용", "TeamTalk", "협의"],
            "차월 대상여부": ["차월대상여부", "차월", "NextMonth", "next"],
            "기록방식": ["기록방식"],
        }

        for key, candidates in synonyms.items():
            idx = find_col_fuzzy(headers, candidates)
            if idx != -1:
                col_map[key] = idx

        # 분포도기록지 학생은 교시별 기록을 함께 싣는다(행 번호 → CICO_설정 줄 → 목표 순번)
        from app.adapters.sheets.cico_store import open_store, school_year, period_slots, SCATTER
        _store = open_store(open_main_sheet()) if "기록방식" in col_map else None
        _set_rows = _store.month_rows(school_year(), month) if _store else []
        _periods = _store.periods_for(school_year(), month) if _store else {}

        # v3 Specific: If session starts at indexed 11, we look for "회차"
        day_columns = []
        for i, h in enumerate(headers):
            h_str = str(h).strip()
            # session columns: "1회차", "2회차" ... or legacy date formats
            if "회차" in h_str:
                day_columns.append({"index": i, "label": h_str})
            elif h_str.isdigit() and 1 <= int(h_str) <= 31:
                day_columns.append({"index": i, "label": h_str})
            elif "-" in h_str and len(h_str) == 5:
                day_columns.append({"index": i, "label": h_str})

        # Tier2 and Tier3 check columns
        tier2_idx = col_map.get("Tier2", 3)
        tier3_idx = col_map.get("Tier3", 4)

        # Student code extraction if merged in column C: Name(Code)
        import re

        # Build student rows
        students = []

        for row_idx, row in enumerate(all_values[1:], start=2):
            if len(row) <= max(tier2_idx, tier3_idx, col_map.get("학생명", 2)):
                continue

            is_tier2 = str(row[tier2_idx]).strip().upper()
            # We treat CICO students as those with Tier2='O' or anything truthy
            if is_tier2 not in ["O", "V", "대상", "TRUE", "CHECK", "Y"]:
                continue

            raw_name = str(row[col_map.get("학생명", 2)]).strip()
            # Extract code from "Name(Code)" if name column has it
            extracted_code = ""
            name_only = raw_name
            code_match = re.search(r'\((.*?)\)', raw_name)
            if code_match:
                extracted_code = code_match.group(1).strip()
                name_only = raw_name.replace(f"({extracted_code})", "").strip()

            # Use explicit code column if found and not empty
            code_val = str(row[col_map["학생코드"]]).strip() if "학생코드" in col_map and col_map["학생코드"] < len(row) else ""
            if not code_val:
                code_val = extracted_code

            student = {
                "row": row_idx,
                "번호": row[col_map.get("번호", 0)] if col_map.get("번호", 0) < len(row) else "",
                "학급": row[col_map.get("학급", 1)] if col_map.get("학급", 1) < len(row) else "",
                "학생코드": code_val,
                "학생명": name_only,
                "Tier2": is_tier2,
                "Tier3": str(row[tier3_idx]).strip() if tier3_idx < len(row) else "X",
                "목표행동": row[col_map.get("목표행동", 5)] if col_map.get("목표행동", 5) < len(row) else "",
                "목표행동 유형": row[col_map.get("목표행동 유형", 6)] if col_map.get("목표행동 유형", 6) < len(row) else "",
                "척도": row[col_map.get("척도", 7)] if col_map.get("척도", 7) < len(row) else "",
                "입력 기준": row[col_map.get("입력 기준", 8)] if col_map.get("입력 기준", 8) < len(row) else "",
                "목표 달성 기준": row[col_map.get("목표 달성 기준", 9)] if col_map.get("목표 달성 기준", 9) < len(row) else "",
                "수행_발생률": "", # Recalculated below
                "목표_달성_여부": "",
                "기록방식": row[col_map["기록방식"]] if "기록방식" in col_map and col_map["기록방식"] < len(row) else "",
                "days": {}
            }
            if student["기록방식"] == SCATTER and 0 <= row_idx - 2 < len(_set_rows):
                goal = _set_rows[row_idx - 2].get("목표", "") or "1"
                student["periods"] = _periods.get((code_val, goal), {})
                student["period_slots"] = period_slots(student["학급"])

            # Fill day/session values
            for dc in day_columns:
                idx = dc["index"]
                val = row[idx] if idx < len(row) else ""
                student["days"][dc["label"]] = val

            # Auto-calculate rate
            calc_result = _calculate_cico_rate(student)
            student["수행_발생률"] = calc_result["rate_str"]
            student["목표_달성_여부"] = calc_result["achieved"]
            student["rate_num"] = calc_result["rate_num"]
            student["input_days"] = calc_result["input_days"]
            student["total_days"] = calc_result["total_days"]

            students.append(student)

        # Calculate individual and global weekly trends
        chunk_size = 5
        weekly_summary = []

        # 1. Individual Weekly Trends
        for s in students:
            s["weekly_trend"] = []
            for i in range(0, len(day_columns), chunk_size):
                chunk_cols = day_columns[i:i + chunk_size]
                week_label = f"W{i//chunk_size + 1}"
                # Create subset of days for this week
                subset_days = {dc["label"]: s["days"].get(dc["label"], "") for dc in chunk_cols}
                res = _calculate_cico_rate({**s, "days": subset_days})
                if res["rate_num"] is not None:
                    s["weekly_trend"].append({"week": week_label, "rate": round(res["rate_num"], 1)})

        # 2. Global Weekly Summary
        for i in range(0, len(day_columns), chunk_size):
            chunk_cols = day_columns[i:i + chunk_size]
            week_label = f"W{i//chunk_size + 1}"

            all_rates = []
            for s in students:
                subset_days = {dc["label"]: s["days"].get(dc["label"], "") for dc in chunk_cols}
                res = _calculate_cico_rate({**s, "days": subset_days})
                if res["rate_num"] is not None:
                    all_rates.append(res["rate_num"])

            if all_rates:
                avg_rate = sum(all_rates) / len(all_rates)
                weekly_summary.append({"week": week_label, "rate": round(avg_rate, 1)})

        # Calculate summary for comprehensive AI analysis
        summary = {
            "total_students": len(students),
            "avg_rate": round(sum(float(s.get("rate_num", 0) or 0) for s in students) / len(students), 1) if students else 0,
            "achieved_count": sum(1 for s in students if s.get("목표_달성_여부", "") == "O"),
            "not_achieved_count": sum(1 for s in students if s.get("목표_달성_여부", "") == "X"),
            "weekly_trend": weekly_summary
        }

        result = {
            "month": month_name,
            "day_columns": day_columns,
            "students": students,
            "summary": summary,
            "weekly_trend": weekly_summary,
            "col_map": {k: v for k, v in col_map.items()}
        }
        set_cached(cache_key, result)
        return result

    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting monthly CICO data: {e}")
        return {"error": str(e)}


def update_monthly_cico_cells(month: int, updates: list, student_code_override: str = None):
    """
    Batch update cells in a monthly sheet.
    updates = [{"row": 5, "col": 12, "value": "O"}, ...]
    col can be a column index (1-based) or a header name.
    """
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return {"error": "Sheet not accessible"}

    if not client: return {"error": "Sheet not accessible"}
    try:
        sheet = open_main_sheet(client)
        month_name = f"{month}월"

        try:
            ws = get_worksheet_fuzzy(sheet, month_name)
            if not ws:
                return {"error": f"'{month_name}' 시트가 없습니다."}
        except SheetUnavailable:
            raise
        except Exception:
            logger.warning("처리 중 오류(무시하고 계속)", exc_info=True)
            return {"error": f"'{month_name}' 시트를 찾는 중 오류 발생"}

        headers = ws.row_values(1)
        all_values = safe_get_all_values(ws)

        # Determine student_code column index for override lookup
        # Check for v3 column "학생명(코드)" or explicit "학생코드"
        code_col_idx = -1
        for idx, h in enumerate(headers):
            h_str = str(h).strip()
            if "학생코드" in h_str or "Code" in h_str or "(코드)" in h_str:
                code_col_idx = idx # 0-based
                break

        # Build batch update
        cells_to_update = []
        rows_to_recalc = set()

        import re

        for u in updates:
            row = u.get("row")
            col = u.get("col")
            value = u.get("value", "")

            # If row is None, try to find by student_code_override
            if row is None and student_code_override and code_col_idx != -1:
                found_row = -1
                for r_idx, r_val in enumerate(all_values):
                    if r_idx == 0: continue

                    if len(r_val) > code_col_idx:
                        cell_val = str(r_val[code_col_idx]).strip()
                        # Direct match or extract from "Name(Code)"
                        if cell_val == str(student_code_override).strip():
                            found_row = r_idx + 1
                            break

                        # Check inside parentheses
                        match = re.search(r'\((.*?)\)', cell_val)
                        if match and match.group(1).strip() == str(student_code_override).strip():
                            found_row = r_idx + 1
                            break

                if found_row != -1:
                    row = found_row

            if not row:
                if settings.ENVIRONMENT.lower() != "production":
                    logger.debug("Row not specified and could not be resolved.")
                continue

            # If col is a string (header name), convert to column index
            if isinstance(col, str):
                col_idx = -1
                # 1. Exact or Fuzzy match
                # Use synonyms similar to get_monthly_cico_data
                synonym_candidates = {
                    "수행/발생률": ["수행/발생률", "수행률", "발생률", "Rate"],
                    "목표 달성 여부": ["목표 달성 여부", "달성여부", "Achieved"],
                }

                if col in headers:
                    col_idx = headers.index(col) + 1
                else:
                    # Check synonyms
                    for formal_key, cands in synonym_candidates.items():
                        if col == formal_key:
                            col_to_find = cands
                            idx = find_col_fuzzy(headers, col_to_find)
                            if idx != -1:
                                col_idx = idx + 1
                                break

                if col_idx == -1:
                    # 2. Flexible match for Sessions (1회차, 1일, 1...)
                    import re
                    match = re.search(r'^(\d+)', str(col))
                    if match:
                        num = int(match.group(1))
                        for idx, h in enumerate(headers):
                            h_match = re.search(r'^(\d+)', str(h))
                            if h_match and int(h_match.group(1)) == num:
                                col_idx = idx + 1
                                break

                if col_idx != -1:
                    col = col_idx
                else:
                    if settings.ENVIRONMENT.lower() != "production":
                        logger.warning(f"DEBUG: Column '{col}' not found in headers")
                    continue  # Skip unknown columns

            if row and col:
                cells_to_update.append({
                    "range": f"{_col_letter(col)}{row}",
                    "values": [[value]]
                })
                rows_to_recalc.add(row)

        # Recalculate the derived rate/achievement cells with the same logic
        # used by GET /cico/monthly.  The previous write path only counted O/X
        # values, which overwrote numeric-scale rows with incorrect 0% results.
        try:
            def find_col_regex(pattern):
                for idx, h in enumerate(headers):
                    if re.search(pattern, str(h)):
                        return idx
                return -1

            rate_idx = find_col_regex(r'수행.*률|발생.*률|Rate')
            achieved_idx = find_col_regex(r'달성.*여부|성공.*여부')
            goal_idx = find_col_regex(r'달성.*기준|목표.*기준')
            type_idx = find_col_regex(r'행동.*유형')
            scale_idx = find_col_regex(r'^척도$|Scale')
            baseline_idx = find_col_regex(r'입력.*기준|베이스라인|Baseline')

            if rate_idx == -1:
                if settings.ENVIRONMENT.lower() != "production":
                    logger.warning("DEBUG: '수행/발생률' column missing, skipping calculation")

            day_cols = []
            for idx, h in enumerate(headers):
                match = re.search(r'^(\d{1,2})[-/.](\d{1,2})$|^(\d{1,2})(일)?$', str(h).strip())
                if match:
                    day_cols.append(idx)

            if rate_idx != -1:
                if settings.ENVIRONMENT.lower() != "production":
                    logger.debug(f"Recalculating {len(rows_to_recalc)} rows...")
                for r_idx in rows_to_recalc:
                    row_data_idx = r_idx - 1
                    if row_data_idx < len(all_values):
                        row_data = list(all_values[row_data_idx])
                    else:
                        if settings.ENVIRONMENT.lower() != "production":
                            logger.debug(f"Row {r_idx} out of bounds")
                        continue

                    if len(row_data) < len(headers):
                        row_data.extend([""] * (len(headers) - len(row_data)))

                    # Apply pending writes to the in-memory row before calculating.
                    for u in updates:
                        if u.get("row") == r_idx:
                            c = u.get("col")
                            c_idx = -1
                            if isinstance(c, int):
                                c_idx = c - 1
                            elif isinstance(c, str):
                                if c in headers:
                                    c_idx = headers.index(c)
                                elif f"{c}일" in headers:
                                    c_idx = headers.index(f"{c}일")

                            if c_idx != -1 and 0 <= c_idx < len(row_data):
                                row_data[c_idx] = u.get("value", "")

                    calc_input = {
                        "days": {str(headers[dc]): row_data[dc] for dc in day_cols},
                        "척도": row_data[scale_idx] if scale_idx != -1 else "O/X(발생)",
                        "목표행동 유형": row_data[type_idx] if type_idx != -1 else "증가 목표행동",
                        "입력 기준": row_data[baseline_idx] if baseline_idx != -1 else 0,
                        "목표 달성 기준": row_data[goal_idx] if goal_idx != -1 else "80% 이상",
                    }
                    calc_result = _calculate_cico_rate(calc_input)
                    final_rate_str = calc_result["rate_str"]
                    is_achieved = calc_result["achieved"]

                    cells_to_update.append({
                        "range": f"{_col_letter(rate_idx + 1)}{r_idx}",
                        "values": [[final_rate_str]]
                    })
                    if achieved_idx != -1:
                        cells_to_update.append({
                            "range": f"{_col_letter(achieved_idx + 1)}{r_idx}",
                            "values": [[is_achieved]]
                        })
                    if settings.ENVIRONMENT.lower() != "production":
                        logger.debug(f"Row {r_idx} Calculated - Rate: {final_rate_str}, Achieved: {is_achieved}")

        except SheetUnavailable:
            raise
        except Exception as e:
            if settings.ENVIRONMENT.lower() != "production":
                logger.error(f"DEBUG: Error in recalculation loop: {e}")
            pass # Continue to update whatever we have

        # Batch update using gspread
        if cells_to_update:
            ws.batch_update([{
                "range": c["range"],
                "values": c["values"]
            } for c in cells_to_update])

        # Invalidate CICO cache for this month
        cur_year = now_kst().year
        invalidate_cache(f"sheet:cico:{cur_year}:{month:02d}")
        invalidate_cache(f"sheet:cico:raw:{cur_year}:{month:02d}")
        invalidate_cache(f"sheet:cico:{month}")
        clear_cache("daily_cico")

        return {"message": f"{len(cells_to_update)} cells updated"}

    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error updating monthly CICO cells: {e}")
        return {"error": str(e)}


def update_cico_periods(month: int, cells: list):
    """분포도기록지 칸 저장. cells = [{"row": 월별 표 행, "col": 날짜 열(1부터), "period": "3교시", "value": "O"}]"""
    from app.adapters.sheets.cico_store import open_store, school_year, full_date
    sy = school_year()
    store = open_store(open_main_sheet())
    rows = store.month_rows(sy, month)
    header = get_cico_raw_sheet_values(month)[0]
    items = []
    for c in cells:
        srow = rows[c["row"] - 2] if 0 <= c["row"] - 2 < len(rows) else None
        label = header[c["col"] - 1] if 0 < c["col"] <= len(header) else ""
        if srow and label:
            items.append((full_date(sy, label), srow.get("학생코드", ""), srow.get("목표", "") or "1", c["period"], c["value"]))
    store.upsert_records(sy, items)
    cur_year = now_kst().year
    for k in (f"sheet:cico:{cur_year}:{month:02d}", f"sheet:cico:raw:{cur_year}:{month:02d}", f"sheet:cico:{month}"):
        invalidate_cache(k)
    # 다시 계산한 수행률·달성 여부를 CICO_설정에도 남긴다(시트에서 볼 때 맞도록)
    data = get_monthly_cico_data(month)
    touched = {c["row"] for c in cells}
    store.update_settings([(rows[s["row"] - 2]["_row"], h, s[k]) for s in data.get("students", []) if s["row"] in touched
                           for h, k in (("수행/발생률", "수행_발생률"), ("목표 달성 여부", "목표_달성_여부"))])
    invalidate_cache(f"sheet:cico:{cur_year}:{month:02d}")
    return {"message": f"{len(items)} cells updated"}


def update_student_cico_settings(month: int, student_code: str, settings_data: dict, row_index: int = None):
    """
    Update CICO settings for a student in a monthly sheet.
    settings_data can include: 목표행동, 목표행동 유형, 척도, 입력 기준, 목표 달성 기준
    If row_index is provided, it targets that specific row.
    """
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return {"error": "Sheet not accessible"}

    if not client: return {"error": "Sheet not accessible"}
    try:
        sh = open_main_sheet(client)
        month_name = f"{month}월"

        ws = get_worksheet_fuzzy(sh, month_name)
        if not ws:
            return {"error": f"'{month_name}' 시트가 없습니다."}

        all_values = safe_get_all_values(ws)
        headers = all_values[0]

        target_row = row_index

        if not target_row:
            # Find student row by code if row_index not provided
            # Robust lookup for v3
            import re
            code_idx = -1
            for idx, h in enumerate(headers):
                h_str = str(h).strip()
                if "학생코드" in h_str or "Code" in h_str or "(코드)" in h_str:
                    code_idx = idx
                    break

            if code_idx != -1:
                for i, row in enumerate(all_values[1:], start=2):
                    if len(row) > code_idx:
                        cell_val = str(row[code_idx]).strip()
                        if cell_val == str(student_code).strip():
                            target_row = i
                            break
                        # Check "Name(Code)"
                        match = re.search(r'\((.*?)\)', cell_val)
                        if match and match.group(1).strip() == str(student_code).strip():
                            target_row = i
                            break

        if not target_row:
            return {"error": f"학생코드 {student_code} 또는 행번호 {row_index}를 찾을 수 없습니다."}

        # Update settings columns
        updates = []
        for key, value in settings_data.items():
            if key in headers:
                col = headers.index(key) + 1  # 1-based
                updates.append({"range": f"{_col_letter(col)}{target_row}", "values": [[value]]})

        if updates:
            ws.batch_update(updates)

        # Invalidate CICO cache for this month
        cur_year = now_kst().year
        invalidate_cache(f"sheet:cico:{cur_year}:{month:02d}")
        invalidate_cache(f"sheet:cico:raw:{cur_year}:{month:02d}")
        invalidate_cache(f"sheet:cico:{month}")
        clear_cache("daily_cico")

        return {"message": f"Settings updated for {student_code} at row {target_row}"}

    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error updating CICO settings: {e}")
        return {"error": str(e)}


def _col_letter(col_num: int) -> str:
    """Convert 1-based column number to letter (1=A, 2=B, ..., 27=AA)."""
    result = ""
    while col_num > 0:
        col_num, remainder = divmod(col_num - 1, 26)
        result = chr(65 + remainder) + result
    return result


def get_cico_report_data(month: int):
    """
    Get T2 CICO report data for decision making with cache optimization.
    Returns per-student data with monthly trends and system recommendations.
    """
    kst_now = now_kst()
    target_year = kst_now.year
    report_cache_key = f"sheet:cico:report:{target_year}:{month:02d}"

    if month == kst_now.month:
        report_ttl = 60
    elif month < kst_now.month:
        report_ttl = 3600
    else:
        report_ttl = 60

    cached_report = get_cached(report_cache_key, ttl=report_ttl)
    if cached_report is not None:
        return cached_report

    month_name = f"{month}월"
    all_values = get_cico_raw_sheet_values(month)
    if not all_values or len(all_values) < 2:
        client = get_sheets_client()
        if not client or not current_sheet_url():
            return {"error": "Sheet not accessible"}
        try:
            sheet = open_main_sheet(client)
            ws = get_worksheet_fuzzy(sheet, month_name)
            if not ws:
                return {"error": f"'{month_name}' 시트가 없습니다."}
        except SheetUnavailable:
            raise
        except Exception:
            logger.warning("처리 중 오류(무시하고 계속)", exc_info=True)
            return {"error": f"'{month_name}' 시트를 찾는 중 오류 발생"}
        return {"students": [], "summary": {}}

    try:
        headers = all_values[0]

        # Column indices
        # Column indices with synonyms
        col_idx = {}
        synonyms = {
            "번호": ["번호", "No"],
            "학급": ["학급", "Class"],
            "학생코드": ["학생코드", "Code"],
            "학생명": ["학생명", "Name", "이름"],
            "Tier2": ["Tier2", "CICO"],
            "목표행동": ["목표행동", "Target"],
            "목표행동 유형": ["목표행동유형", "Type"],
            "척도": ["척도", "Scale"],
            "입력 기준": ["입력기준"],
            "목표 달성 기준": ["목표달성기준"],
            "수행/발생률": ["수행/발생률", "수행률", "발생률", "성취율", "Rate"],
            "목표 달성 여부": ["목표달성여부", "달성여부", "Achieved"],
            "팀 협의 내용": ["팀협의내용", "협의내용"]
        }

        for key, candidates in synonyms.items():
            idx = find_col_fuzzy(headers, candidates)
            if idx != -1:
                col_idx[key] = idx

        # Ensure essentials
        if "수행/발생률" not in col_idx:  # Critical for report
             # Try simple search default
             try: col_idx["수행/발생률"] = headers.index("수행/발생률")
             except: pass

        # Get multi-month trends (전체 학기: 3월 ~ 현재 달). The X축 is pinned to
        # 3~12월 on the client, so this needs every prior month's data, not just
        # the last 2 - each past month is cached for an hour, so this only costs
        # extra Sheets reads on a cold cache.
        months_list = ["3월", "4월", "5월", "6월", "7월", "8월", "9월", "10월", "11월", "12월"]
        month_idx = months_list.index(month_name) if month_name in months_list else -1

        # Collect rates from previous months using cached raw values
        prev_rates = {}  # {(code, goal, type, scale, criterion, baseline): [rate_list]}
        if month_idx >= 0:
            start_m = 0
            for mi in range(start_m, month_idx):
                m_name = months_list[mi]
                try:
                    m_num = int(m_name.replace("월", ""))
                    m_rows = get_cico_raw_sheet_values(m_num)
                    if not m_rows or len(m_rows) < 2:
                        continue
                    m_headers = m_rows[0]
                    # The generated sheet's column is the combined "학생명(코드)"
                    # (see create_monthly_cico_sheet's fixed_headers), never a bare
                    # "학생코드" column - an exact "학생코드" lookup never matches, so
                    # this always found 0 previous months regardless of student/month.
                    m_target_idx = find_col_fuzzy(m_headers, ["목표행동", "Target"])
                    m_tier_idx = find_col_fuzzy(m_headers, ["Tier2", "CICO"])
                    m_code_idx = find_col_fuzzy(m_headers, ["학생코드", "Code", "학생명(코드)"])
                    m_rate_idx = find_col_fuzzy(m_headers, ["수행/발생률", "수행률", "발생률", "성취율", "Rate"])
                    m_scale_idx = find_col_fuzzy(m_headers, ["척도", "Scale"])
                    m_type_idx = find_col_fuzzy(m_headers, ["목표행동유형", "목표행동 유형", "Type"])
                    m_goal_idx = find_col_fuzzy(m_headers, ["목표달성기준", "목표 달성 기준"])
                    m_baseline_idx = find_col_fuzzy(m_headers, ["입력기준", "입력 기준(베이스라인)", "입력 기준"])

                    # 해당 월의 일자 컬럼(예: "07-01", "1", "1회차") 탐지 - 저장된
                    # "수행/발생률" 셀은 그 달이 "현재 달"이었을 때 이후로 다시
                    # 계산되지 않아 비어있거나("-") 오래된 값일 수 있으므로,
                    # 현재 달 행과 동일하게 실제 일별 입력값에서 매번 재계산한다.
                    m_date_cols = []
                    for i, h in enumerate(m_headers):
                        h_str = str(h).strip()
                        if re.match(r"^\d{2}-\d{2}$", h_str):
                            m_date_cols.append({"index": i, "label": h_str})
                        elif h_str.isdigit() and 1 <= int(h_str) <= 31:
                            m_date_cols.append({"index": i, "label": h_str})
                        elif "회차" in h_str:
                            m_date_cols.append({"index": i, "label": h_str})

                    if m_tier_idx >= 0 and m_code_idx >= 0 and m_rate_idx >= 0:
                        for row in m_rows[1:]:
                            if len(row) > max(m_tier_idx, m_code_idx, m_rate_idx):
                                if str(row[m_tier_idx]).strip().upper() == "O":
                                    code_cell = str(row[m_code_idx]).strip()
                                    # Extract the bare numeric code from a combined
                                    # "이름(코드)" cell so it matches the current
                                    # month's code (see the code_paren_match handling
                                    # above for the same normalization).
                                    m_code_match = re.search(r"\((\d+)\)\s*$", code_cell)
                                    code = m_code_match.group(1) if m_code_match else code_cell
                                    rate = row[m_rate_idx]

                                    if m_date_cols:
                                        m_days_dict = {
                                            dc["label"]: str(row[dc["index"]]).strip()
                                            for dc in m_date_cols if dc["index"] < len(row)
                                        }
                                        m_calc = _calculate_cico_rate({
                                            "days": m_days_dict,
                                            "척도": row[m_scale_idx] if m_scale_idx >= 0 and m_scale_idx < len(row) else "",
                                            "목표행동 유형": row[m_type_idx] if m_type_idx >= 0 and m_type_idx < len(row) else "",
                                            "목표 달성 기준": row[m_goal_idx] if m_goal_idx >= 0 and m_goal_idx < len(row) else "",
                                            "입력 기준": row[m_baseline_idx] if m_baseline_idx >= 0 and m_baseline_idx < len(row) else 0,
                                        })
                                        rate = m_calc["rate_str"] if m_calc["rate_num"] is not None else "-"

                                    def cell(idx):
                                        return str(row[idx]).strip() if 0 <= idx < len(row) else ""
                                    goal_key = (code, cell(m_target_idx), cell(m_type_idx), cell(m_scale_idx), cell(m_goal_idx), cell(m_baseline_idx))
                                    if all(goal_key[:5]):
                                        prev_rates.setdefault(goal_key, []).append({"month": m_name, "rate": rate})
                except SheetUnavailable:
                    raise
                except Exception:
                    continue

        # Build student report data
        tier2_idx = col_idx.get("Tier2", -1)
        students = []
        total_rate_sum = 0
        total_rate_count = 0
        achieved_count = 0

        import re as _re

        # Detect date columns in current sheet
        date_cols_cur = []
        for i, h in enumerate(headers):
            h_str = str(h).strip()
            if _re.match(r"^\d{2}-\d{2}$", h_str):
                date_cols_cur.append({"index": i, "label": h_str})
            elif h_str.isdigit() and 1 <= int(h_str) <= 31:
                date_cols_cur.append({"index": i, "label": h_str})
            elif "회차" in h_str:
                date_cols_cur.append({"index": i, "label": h_str})

        # Load previous month daily data (improved matching) using cached raw values
        prev_month_num = month - 1
        prev_daily = {}  # {code: [daily_entries]}
        if prev_month_num >= 3:
            try:
                pm_vals = get_cico_raw_sheet_values(prev_month_num)
                if pm_vals and len(pm_vals) >= 2:
                    pm_hdrs = pm_vals[0]
                    pm_date_cols = []
                    for i, h in enumerate(pm_hdrs):
                        h_str = str(h).strip()
                        if _re.match(r"^\d{2}-\d{2}$", h_str):
                            pm_date_cols.append({"index": i, "label": h_str})
                        elif h_str.isdigit() and 1 <= int(h_str) <= 31:
                            pm_date_cols.append({"index": i, "label": h_str})
                        elif "회차" in h_str:
                            pm_date_cols.append({"index": i, "label": h_str})
                    pm_code_idx = next((j for j, h in enumerate(pm_hdrs) if str(h).strip() in ["학생코드","Code","코드"]), -1)
                    pm_name_idx = next((j for j, h in enumerate(pm_hdrs) if str(h).strip() in ["학생명","Name","이름","학생"]), -1)
                    pm_tier2_idx = next((j for j, h in enumerate(pm_hdrs) if str(h).strip() in ["Tier2","CICO","Tier2(CICO)"]), -1)
                    for pm_row in pm_vals[1:]:
                        if len(pm_row) == 0:
                            continue
                        # Filter: only Tier2=O rows, but if col not found include all
                        if pm_tier2_idx >= 0 and len(pm_row) > pm_tier2_idx:
                            if str(pm_row[pm_tier2_idx]).strip() not in ["O", "o", "V"]:
                                continue
                        # Get code (primary) or name (fallback)
                        pcode = ""
                        if pm_code_idx >= 0 and len(pm_row) > pm_code_idx:
                            pcode = str(pm_row[pm_code_idx]).strip()
                        if not pcode and pm_name_idx >= 0 and len(pm_row) > pm_name_idx:
                            pcode = str(pm_row[pm_name_idx]).strip()
                        if not pcode:
                            continue
                        day_entries = [
                            {"date": dc["label"], "value": str(pm_row[dc["index"]]).strip() if dc["index"] < len(pm_row) else "", "is_prev": True}
                            for dc in pm_date_cols
                        ]
                        # Store under both raw code and name-stripped versions for fuzzy match
                        prev_daily[pcode] = day_entries
                        # Also store under code-only if pcode contains parentheses
                        if "(" in pcode:
                            inner = pcode[pcode.index("(")+1:pcode.rindex(")")] if ")" in pcode else ""
                            if inner:
                                prev_daily[inner] = day_entries
                            outer = pcode[:pcode.index("(")].strip()
                            if outer:
                                prev_daily[outer] = day_entries
            except SheetUnavailable:
                raise
            except Exception as e:
                logger.error(f"prev_daily load error: {e}")
                pass

        # Name fallback mapping
        code_to_name = {}
        try:
            beable_mapping = get_beable_code_mapping() or {}
            code_to_name = {info['student_code']: info['student_name'] for info in beable_mapping.values()}
        except SheetUnavailable:
            raise
        except Exception:
            pass

        # TierStatus for concurrent tier detection
        tier_status_records = {}
        try:
            status_list = fetch_student_status() or []
            for sr in status_list:
                sc = str(sr.get("학생코드", "")).strip()
                if sc:
                    tier_status_records[sc] = sr
        except SheetUnavailable:
            raise
        except Exception:
            pass

        # 그 달의 SST·Tier3(월별 표). 표가 없는 단계는 TierStatus(지금)로 본다.
        month_tiers = None
        try:
            from app.services.tier_monthly import month_state
            month_tiers = month_state(month)
        except SheetUnavailable:
            raise
        except Exception:
            logger.warning("CICO 리포트: 월별 Tier 읽기 실패, TierStatus로 판단", exc_info=True)

        for row_idx, row in enumerate(all_values[1:], start=2):
            if tier2_idx < 0 or len(row) <= tier2_idx:
                continue
            if str(row[tier2_idx]).strip() != "O":
                continue

            code_cell = str(row[col_idx.get("학생코드", 2)]).strip() if col_idx.get("학생코드", 2) < len(row) else ""
            # This column sometimes holds "이름(코드)" instead of a bare code (e.g. some
            # monthly CICO sheets are generated with a combined label) - extract the
            # numeric code so downstream class-matching (exact string equality against
            # the roster's 학생코드) still works instead of silently matching nothing.
            code_paren_match = re.search(r"\((\d+)\)\s*$", code_cell)
            code = code_paren_match.group(1) if code_paren_match else code_cell
            name = row[col_idx.get("학생명", 3)] if col_idx.get("학생명", 3) < len(row) and row[col_idx.get("학생명", 3)] not in ["O", "X", ""] else code_to_name.get(code, "")
            rate_str = row[col_idx["수행/발생률"]] if "수행/발생률" in col_idx and col_idx["수행/발생률"] < len(row) else ""
            achieved = row[col_idx["목표 달성 여부"]] if "목표 달성 여부" in col_idx and col_idx["목표 달성 여부"] < len(row) else ""
            goal_str = row[col_idx["목표 달성 기준"]] if "목표 달성 기준" in col_idx and col_idx["목표 달성 기준"] < len(row) else ""
            team_talk = row[col_idx["팀 협의 내용"]] if "팀 협의 내용" in col_idx and col_idx["팀 협의 내용"] < len(row) else ""

            behavior_type_val = row[col_idx.get("목표행동 유형", 5)] if col_idx.get("목표행동 유형", 5) < len(row) else ""
            scale_val = row[col_idx.get("척도", 6)] if col_idx.get("척도", 6) < len(row) else ""

            # Always recompute rate/achieved from this month's daily entries via the
            # same _calculate_cico_rate() used when saving, instead of trusting the
            # sheet's stored "수행/발생률"/"목표 달성 여부" strings. Those columns can
            # still hold values written before a 감소 목표행동 direction fix (or before
            # a 척도/유형 change), which would otherwise silently show a stale/wrong
            # number here even though the underlying daily O/X data is correct.
            rate_num = None
            if date_cols_cur:
                days_dict = {dc["label"]: str(row[dc["index"]]).strip() for dc in date_cols_cur if dc["index"] < len(row)}
                baseline_val = row[col_idx["입력 기준"]] if "입력 기준" in col_idx and col_idx["입력 기준"] < len(row) else 0
                calc_result = _calculate_cico_rate({
                    "days": days_dict,
                    "척도": scale_val,
                    "목표행동 유형": behavior_type_val,
                    "목표 달성 기준": goal_str,
                    "입력 기준": baseline_val,
                })
                if calc_result["rate_num"] is not None:
                    rate_num = calc_result["rate_num"]
                    rate_str = calc_result["rate_str"]
                    achieved = calc_result["achieved"] or achieved
                else:
                    rate_str, achieved = "-", ""

            if rate_num is None and rate_str and rate_str != "-":
                try:
                    r = float(rate_str.replace("%", ""))
                    rate_num = r if "%" in rate_str else (r * 100 if r <= 1 else r)
                except ValueError:
                    pass

            if rate_num is not None:
                total_rate_sum += rate_num
                total_rate_count += 1

            if achieved == "O":
                achieved_count += 1

            target_val = str(row[col_idx["목표행동"]]).strip() if "목표행동" in col_idx and col_idx["목표행동"] < len(row) else ""
            baseline_val = str(row[col_idx["입력 기준"]]).strip() if "입력 기준" in col_idx and col_idx["입력 기준"] < len(row) else ""
            goal_key = (code, target_val, str(behavior_type_val).strip(), str(scale_val).strip(), str(goal_str).strip(), baseline_val)
            same_current = sum(1 for candidate in all_values[1:] if (
                col_idx.get("학생코드", 2) < len(candidate)
                and str(candidate[col_idx.get("학생코드", 2)]).strip() == code_cell
                and all(str(candidate[col_idx[k]]).strip() == str(row[col_idx[k]]).strip()
                        for k in ("목표행동", "목표행동 유형", "척도", "목표 달성 기준", "입력 기준")
                        if k in col_idx and col_idx[k] < len(candidate) and col_idx[k] < len(row))
            ))
            history = prev_rates.get(goal_key, []) if all(goal_key[:5]) and same_current == 1 else []
            # 같은 목표가 한 달에 중복되면 어느 행이 같은 목표인지 알 수 없다.
            trend = [t for t in history if sum(1 for x in history if x["month"] == t["month"]) == 1]
            trend.append({"month": month_name, "rate": rate_str})

            # Daily data (current month)
            daily_data = [
                {"date": dc["label"], "value": str(row[dc["index"]]).strip() if dc["index"] < len(row) else "", "is_prev": False}
                for dc in date_cols_cur
            ]

            # Previous month daily data (fuzzy code match)
            prev_daily_data = prev_daily.get(code, [])
            if not prev_daily_data and name:
                # Try name-based key
                prev_daily_data = prev_daily.get(name, [])
            if not prev_daily_data:
                # Try partial match: code might be "최도윤(2211)" vs key "2211"
                for k, v in prev_daily.items():
                    if code and (code in k or k in code):
                        prev_daily_data = v
                        break

            # Concurrent tier detection
            ts = tier_status_records.get(code, {})
            has_sst = str(ts.get("Tier2(SST)", "")).strip() == "O"
            has_t3  = str(ts.get("Tier3", "")).strip() == "O" or str(ts.get("Tier3+", "")).strip() == "O"
            has_t3plus = str(ts.get("Tier3+", "")).strip() == "O"
            if month_tiers and month_tiers["ready"]["sst"]:
                has_sst = code in month_tiers["sst"]
            if month_tiers and month_tiers["ready"]["t3"]:
                has_t3 = code in month_tiers["t3"]
                has_t3plus = month_tiers["t3"].get(code) == "Tier3+"
            cico_only = not (has_sst or has_t3)

            # Goal number parsing. rate_num is always attainment (higher =
            # better) after _calculate_cico_rate(), so translate a "이하"
            # criterion (e.g. "10% 이하" occurrence) to its attainment
            # equivalent (90%) so every comparison below stays on one scale.
            goal_num = float(CICO_DEFAULT_GOAL)
            try:
                gm = _re.search(r"(\d+(?:\.\d+)?)", goal_str)
                if gm:
                    goal_num = float(gm.group(1))
            except SheetUnavailable:
                raise
            except Exception:
                pass
            effective_goal_num = (100 - goal_num) if "이하" in goal_str else goal_num

            # Decision logic
            decision = "기록 부족: 판단 보류"
            decision_color = "#3b82f6"

            if rate_num is not None:
                all_rates_parsed = []
                for t in trend:
                    try:
                        raw_rate = str(t["rate"]).strip()
                        r = float(raw_rate.replace("%", ""))
                        all_rates_parsed.append(r if "%" in raw_rate else (r * 100 if r <= 1 else r))
                    except (ValueError, AttributeError):
                        all_rates_parsed.append(None)

                last2_high = (
                    len(all_rates_parsed) >= 2 and month_idx > 0 and
                    trend[-2]["month"] == months_list[month_idx - 1] and
                    all(r is not None and r >= effective_goal_num for r in all_rates_parsed[-2:])
                )

                if last2_high and cico_only:
                    decision = "Tier1 하향 권장"
                    decision_color = "#10b981"
                elif last2_high and not cico_only:
                    decision = "CICO 유지 (T3/SST 병행)"
                    decision_color = "#3b82f6"
                elif rate_num >= effective_goal_num:
                    decision = "CICO 유지 (양호)"
                    decision_color = "#3b82f6"
                elif rate_num >= CICO_MID_RATE:
                    decision = "CICO 수정 검토"
                    decision_color = "#f59e0b"
                else:
                    decision = "Tier3 상향 검토"
                    decision_color = "#ef4444"

            students.append({
                "row": row_idx,  # 월별 표 행 번호 — 월별 그리드의 row와 같다(목표가 둘 이상인 학생 구분용)
                "code": code,
                "name": name,
                "class": row[col_idx.get("학급", 1)] if col_idx.get("학급", 1) < len(row) else "",
                "target_behavior": row[col_idx.get("목표행동", 4)] if col_idx.get("목표행동", 4) < len(row) else "",
                "behavior_type": row[col_idx.get("목표행동 유형", 5)] if col_idx.get("목표행동 유형", 5) < len(row) else "",
                "scale": row[col_idx.get("척도", 6)] if col_idx.get("척도", 6) < len(row) else "",
                "goal_criteria": goal_str,
                "goal_num": effective_goal_num,
                "rate": rate_str,
                "rate_num": rate_num,
                "achieved": achieved,
                "trend": trend,
                "daily_data": daily_data,
                "prev_daily_data": prev_daily_data,
                "cico_only": cico_only,
                "has_sst": has_sst,
                "has_t3": has_t3,
                "has_t3plus": has_t3plus,  # 대시보드 병행 조합(Tier3 / Tier3+) 구분용
                "decision": decision,
                "decision_color": decision_color,
                "team_talk": team_talk,
            })


        avg_rate = round(total_rate_sum / total_rate_count, 1) if total_rate_count > 0 else 0

        # Calculate global weekly trend for CICO (Tier 2) report
        # We can aggregate from the student trends
        weekly_trend_map = {} # {week: {sum: X, count: Y}}
        for s in students:
            for t in s.get("trend", []):
                # Only include weeks from the current month if possible, but trend usually covers 3 months
                # For the report page, showing the trend across the 3 months is also valuable.
                w = t["month"] # In this report, "trend" uses "month" labels like "3월"
                r_str = t["rate"]
                try:
                    r = float(r_str.replace("%", ""))
                    if r <= 1: r *= 100
                    if w not in weekly_trend_map:
                        weekly_trend_map[w] = {"sum": 0, "count": 0}
                    weekly_trend_map[w]["sum"] += r
                    weekly_trend_map[w]["count"] += 1
                except:
                    pass

        overall_weekly_trend = []
        for w in months_list:
            if w in weekly_trend_map:
                overall_weekly_trend.append({
                    "week": w,
                    "rate": round(weekly_trend_map[w]["sum"] / weekly_trend_map[w]["count"], 1)
                })

        # Total roster count for percentage
        total_roster = 0
        try:
            all_status = fetch_student_status() or []
            total_roster = len([r for r in all_status if str(r.get("학생코드","")).strip()])
        except SheetUnavailable:
            raise
        except Exception:
            pass

        result = {
            "month": month_name,
            "students": students,
            "summary": {
                "total_students": len(set(s["code"] for s in students)),
                "total_roster": total_roster,
                "avg_rate": avg_rate,
                "achieved_count": achieved_count,
                "not_achieved_count": len(students) - achieved_count,
                "weekly_trend": overall_weekly_trend,
            }
        }
        set_cached(report_cache_key, result)
        return result

    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting CICO report data: {e}")
        return {"error": str(e)}


def get_tier3_report_data(start_date: str = None, end_date: str = None, class_id: str = None):
    """
    Get Tier3 report data for decision making.
    Returns Tier3 student list with crisis behavior stats.
    """
    # 1. Get Tier3 students from TierStatus
    records = fetch_student_status()
    if not records:
         return {"error": "TierStatus sheet not accessible or empty"}

    tier3_students = []
    seen_codes = set()  # Prevent duplicate entries
    for r in records:
        student_code = str(r.get("학생코드", "")).strip()
        if not student_code or student_code in seen_codes:
            continue

        # Check Tier3+ FIRST (more specific), then Tier3
        is_t3p = str(r.get("Tier3+", "")).strip() == "O"
        is_t3 = str(r.get("Tier3", "")).strip() == "O"

        # Fallback: check legacy "Tier" or "지원단계" column
        if not is_t3 and not is_t3p:
            tier_val = str(r.get("Tier", r.get("지원단계", ""))).strip()
            if "3+" in tier_val:
                is_t3p = True
            elif "3" in tier_val:
                is_t3 = True

        if is_t3 or is_t3p:
            seen_codes.add(student_code)
            tier3_students.append({
                "code": student_code,
                "name": str(r.get("학생이름", "")).strip(),
                "class": str(r.get("학급", "")).strip(),
                "tier": "Tier3+" if is_t3p else "Tier3",
                "beable_code": str(r.get("BeAble코드", "")).strip(),
                "memo": str(r.get("메모", "")).strip(),
            })

    # Filter by class_id if specified (class managers see only their class)
    if class_id:
        try:
            from app.api.deps import in_scope
            tier3_students = [s for s in tier3_students if in_scope(s.get("class"), class_id)]
        except SheetUnavailable:
            raise
        except Exception:
            tier3_students = [s for s in tier3_students if str(s["code"]).startswith(str(class_id))]

    if not tier3_students:
        return {
            "students": [],
            "summary": {"total_students": 0, "total_incidents": 0, "avg_intensity": 0},
        }

    # 2. Get behavior data from main sheet
    raw_data = fetch_all_records()
    if not raw_data:
        # Return students without behavior data
        for s in tier3_students:
            s.update({"incidents": 0, "max_intensity": 0, "avg_intensity": 0,
                      "behavior_types": [], "weekly_trend": [], "weekly_trend_freq": [],
                      "decision": "Tier3 유지", "decision_color": "#ef4444"})
        return {
            "students": tier3_students,
            "summary": {"total_students": len(set(s["code"] for s in tier3_students)), "total_incidents": 0, "avg_intensity": 0},
        }

    df = pd.DataFrame(raw_data)

    def robust_parse_dates(date_series):
        import pandas as pd
        cleaned = date_series.astype(str).replace(r'[^\d]+', '-', regex=True).str.strip('-')
        return pd.to_datetime(cleaned, errors='coerce')

    # Always create date_obj for date filtering and trend computation
    date_col = '행동발생날짜' if '행동발생날짜' in df.columns else ('행동발생 날짜' if '행동발생 날짜' in df.columns else None)
    if date_col:
        df['date_obj'] = robust_parse_dates(df[date_col])
        if start_date:
            df = df[df['date_obj'] >= pd.to_datetime(start_date)]
        if end_date:
            df = df[df['date_obj'] <= pd.to_datetime(end_date)]

    if '강도' in df.columns:
        def _extract_intensity(v):
            if pd.isna(v) or v == '': return 0
            try:
                # Handle cases like "3 (중)"
                match_val = re.match(r'^(\d+)', str(v).strip())
                return int(match_val.group(1)) if match_val else 0
            except SheetUnavailable:
                raise
            except Exception:
                return 0
        df['강도'] = df['강도'].apply(_extract_intensity).fillna(0).astype(int)

    # Map BeAble codes to student codes
    beable_mapping = get_beable_code_mapping()
    # Build reverse map: student_code -> set of all codes (student_code + beable codes)
    code_to_all_codes = {}
    for beable_key, info in beable_mapping.items():
        sc = str(info.get('student_code', '')).strip()
        if sc:
            if sc not in code_to_all_codes:
                code_to_all_codes[sc] = {sc}
            if beable_key and beable_key != sc:
                code_to_all_codes[sc].add(str(beable_key).strip())

    # Normalize string columns for matching
    if '학생코드' in df.columns:
        df['학생코드'] = df['학생코드'].astype(str).str.strip()
    if '코드번호' in df.columns:
        df['코드번호'] = df['코드번호'].astype(str).str.strip()

    total_incidents = 0
    total_intensity_sum_all = 0

    for student in tier3_students:
        code = student["code"]
        beable_code = student.get("beable_code", "")

        # Build set of all codes this student might appear under
        all_codes = code_to_all_codes.get(code, {code})
        if beable_code:
            all_codes.add(beable_code)
        all_codes.add(code)  # Always include the primary code

        # Filter behavior data matching ANY of the student's codes
        mask = pd.Series(False, index=df.index)
        if '학생코드' in df.columns:
            mask = mask | df['학생코드'].isin(all_codes)
        if '코드번호' in df.columns:
            mask = mask | df['코드번호'].isin(all_codes)
        s_df = df[mask]

        # 보고빈도 = row count (number of form submissions for this student)
        incidents = len(s_df)
        max_intensity = int(s_df['강도'].max()) if not s_df.empty and '강도' in s_df.columns and not pd.isna(s_df['강도'].max()) else 0
        avg_intensity = round(float(s_df['강도'].mean()), 1) if not s_df.empty and '강도' in s_df.columns and not pd.isna(s_df['강도'].mean()) else 0

        # Behavior type breakdown
        behavior_types = []
        if not s_df.empty and '행동유형' in s_df.columns:
            bt_counts = s_df['행동유형'].value_counts()
            behavior_types = [{"name": str(k), "value": int(v)} for k, v in bt_counts.items() if str(k).strip()]

        # 발생빈도 (weekly: sum of actual occurrences for the one dedicated chart)
        weekly_trend_freq = []
        # 보고빈도 weekly (row count per week, for the summary)
        weekly_trend = []

        # --- 날짜 범위 내 모든 주차 생성 (데이터 없는 주차도 0으로 포함) ---
        import datetime as _dt
        all_weeks_in_range = []
        if start_date and end_date:
            try:
                sd_obj = pd.to_datetime(start_date).date()
                ed_obj = pd.to_datetime(end_date).date()
                # 시작일이 속한 주의 월요일부터 순회
                cur = sd_obj - _dt.timedelta(days=sd_obj.weekday())
                while cur <= ed_obj:
                    iso = cur.isocalendar()
                    week_key = f"{iso[0]}-W{iso[1]:02d}"
                    all_weeks_in_range.append(week_key)
                    cur += _dt.timedelta(weeks=1)
            except SheetUnavailable:
                raise
            except Exception:
                all_weeks_in_range = []

        if not s_df.empty and 'date_obj' in s_df.columns:
            s_copy = s_df.copy().dropna(subset=['date_obj'])
            if not s_copy.empty:
                # ISO 연도를 써야 all_weeks_in_range(isocalendar 기준) 키와 연말·연초에도 일치한다
                iso_cal = s_copy['date_obj'].dt.isocalendar()
                s_copy['week'] = iso_cal.week.astype(int)
                s_copy['year'] = iso_cal.year.astype(int)
                # Row count per week (보고빈도)
                w_counts = s_copy.groupby(['year', 'week']).size().reset_index(name='count')
                w_counts_dict = {f"{int(r['year'])}-W{int(r['week']):02d}": int(r['count']) for _, r in w_counts.iterrows()}

                # Sum of 발생빈도 per week
                # fetch_all_records()는 폼 문항을 '발생횟수' 키로 정규화한다. 예전엔 여기서 존재하지 않는
                # '발생빈도' 컬럼을 찾아 주별 합계가 항상 비어 차트가 0으로만 그려졌다.
                f_counts_dict = {}
                freq_col = next((c for c in ('발생횟수', '발생빈도') if c in s_copy.columns), None)
                if freq_col is None:
                    s_copy['발생횟수'] = 1
                    freq_col = '발생횟수'
                def _extract_val(v):
                    return parse_occurrence_count(v, 1)
                s_copy['발생빈도_num'] = s_copy[freq_col].apply(_extract_val)
                f_counts = s_copy.groupby(['year', 'week'])['발생빈도_num'].sum().reset_index(name='freq')
                f_counts_dict = {f"{int(r['year'])}-W{int(r['week']):02d}": int(r['freq']) for _, r in f_counts.iterrows()}

                if all_weeks_in_range and w_counts_dict:
                    # X축 시작: 기간 내 해당 학생의 최초 행동 발생 주차
                    first_data_week = min(w_counts_dict.keys())
                    # 최초 발생 주차부터 end_date까지 모든 주차 포함 (데이터 없는 주차는 0)
                    student_weeks = [wk for wk in all_weeks_in_range if wk >= first_data_week and not is_vacation_week(wk)]
                    for wk in student_weeks:
                        weekly_trend.append({"week": wk, "count": w_counts_dict.get(wk, 0)})
                        weekly_trend_freq.append({"week": wk, "count": f_counts_dict.get(wk, 0)})
                else:
                    # start/end 없거나 데이터 없으면 데이터 있는 주차만
                    for wk_key, cnt in sorted(w_counts_dict.items()):
                        if is_vacation_week(wk_key):
                            continue
                        weekly_trend.append({"week": wk_key, "count": cnt})
                    for wk_key, cnt in sorted(f_counts_dict.items()):
                        if is_vacation_week(wk_key):
                            continue
                        weekly_trend_freq.append({"week": wk_key, "count": cnt})
        # 행동 데이터 없는 경우 → 빈 목록 유지 (최초 발생 주차 기준 불가, 차트에 "데이터 없음" 표시)

        # --- 최근 4주가 모두 0인지 판단 (보고빈도 AND 발생빈도 모두 0) ---
        zero_week_alert = False
        zero_weeks_count = 0
        if len(weekly_trend) >= 4:
            freq_map = {item['week']: item['count'] for item in weekly_trend_freq}
            last4_report = [item['count'] for item in weekly_trend[-4:]]
            last4_occur = [freq_map.get(item['week'], 0) for item in weekly_trend[-4:]]
            if all(c == 0 for c in last4_report) and all(c == 0 for c in last4_occur):
                zero_week_alert = True
                zero_weeks_count = 4

        total_incidents += incidents  # sum of row counts across Tier3 students
        if not s_df.empty and '강도' in s_df.columns:
            total_intensity_sum_all += float(s_df['강도'].sum())

        # Decision logic
        decision = "Tier3 유지"
        decision_color = "#ef4444"

        if incidents == 0:
            decision = "Tier2(CICO) 하향 검토"
            decision_color = "#10b981"
        elif max_intensity >= 5 or incidents >= 10:
            if student["tier"] == "Tier3+":
                decision = "Tier3+ 유지 (위기)"
                decision_color = "#7c3aed"
            else:
                decision = "Tier3+ 상향 검토"
                decision_color = "#7c3aed"
        elif incidents <= 2 and max_intensity < 3:
            decision = "Tier2(CICO) 하향 검토"
            decision_color = "#10b981"
        elif incidents <= 4:
            decision = "Tier3 유지 (관찰)"
            decision_color = "#f59e0b"

        # 최근 4주 모두 0이면 → 행동 통계 기반 의사결정을 override하여 Tier2 하향 검토로 통일
        if zero_week_alert:
            decision = "Tier2(CICO) 하향 검토"
            decision_color = "#10b981"

        student.update({
            "incidents": incidents,  # 보고빈도 (row count)
            "max_intensity": max_intensity,
            "avg_intensity": avg_intensity,
            "behavior_types": behavior_types,
            "weekly_trend": weekly_trend,
            "weekly_trend_freq": weekly_trend_freq,
            "decision": decision,
            "decision_color": decision_color,
            "zero_week_alert": zero_week_alert,
            "zero_weeks_count": zero_weeks_count,
        })

    # Calculate overall weekly trend for T3
    overall_weekly_trend = []
    if not df.empty and 'date_obj' in df.columns:
        # Filter df to include only T3 students
        all_t3_codes = set()
        for sc in seen_codes:
            all_t3_codes.update(code_to_all_codes.get(sc, {sc}))
            # ensure beable codes are also in
            beable_match = next((s.get("beable_code", "") for s in tier3_students if s["code"] == sc), "")
            if beable_match:
                all_t3_codes.add(beable_match)

        mask_t3 = pd.Series(False, index=df.index)
        if '학생코드' in df.columns: mask_t3 = mask_t3 | df['학생코드'].isin(all_t3_codes)
        if '코드번호' in df.columns: mask_t3 = mask_t3 | df['코드번호'].isin(all_t3_codes)

        t3_df_all = df[mask_t3].copy()
        if not t3_df_all.empty:
            t3_df_all['week_key'] = t3_df_all['date_obj'].dt.isocalendar().year.astype(str) + "-W" + t3_df_all['date_obj'].dt.isocalendar().week.astype(str).str.zfill(2)
            w_counts_overall = t3_df_all.groupby('week_key').size().reset_index(name='count')
            overall_weekly_trend = [{"week": row['week_key'], "count": int(row['count'])} for _, row in w_counts_overall.iterrows()]
            overall_weekly_trend.sort(key=lambda x: x["week"])

    overall_avg = round(total_intensity_sum_all / total_incidents, 1) if total_incidents > 0 else 0

    return {
        "students": tier3_students,
        "summary": {
            "total_students": len(seen_codes),
            "weekly_trend": overall_weekly_trend,
            "total_incidents": total_incidents,  # 보고빈도 (row count)
            "avg_intensity": overall_avg,
        },
    }


# =============================
# Board Worksheet (Notices)
# =============================
def get_board_worksheet():
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return None

    try:
        sheet = _with_retry(lambda: open_main_sheet(client))
        try:
            return _with_retry(lambda: sheet.worksheet("Board"), stop_on=(gspread.WorksheetNotFound,))
        except gspread.WorksheetNotFound:
            logger.info("Creating 'Board' worksheet...")
            ws = sheet.add_worksheet(title="Board", rows=100, cols=6)
            ws.append_row(["ID", "Title", "Content", "Author", "CreatedAt", "Views"])
            return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error accessing Board worksheet: {e}")
        return None

def fetch_board_posts():
    cached = get_cached("svc:board")
    if cached is not None:  # 글이 0개여도 캐시로 본다(빈 게시판을 매번 다시 읽지 않게)
        return cached

    ws = get_board_worksheet()
    if not ws:
        return []

    try:
        records = safe_get_all_records(ws)
        valid_records = []
        for r in records:
            # Safer getter with defaults
            pid = str(r.get("ID", ""))
            title = r.get("Title", "")
            content = r.get("Content", "")
            author = r.get("Author", "")
            created_at = r.get("CreatedAt", "")
            # Handle Views being string/int/empty
            try:
                views = int(r.get("Views", 0))
            except:
                views = 0

            if not pid: continue # Skip empty IDs

            valid_records.append({
                "id": pid,
                "title": title,
                "content": content,
                "author": author,
                "created_at": created_at,
                "views": views
            })

        # Robust sort: handle missing or malformed dates
        def parse_date(x):
            val = x.get("created_at", "")
            return val if val else ""

        valid_records.sort(key=parse_date, reverse=True)
        set_cached("svc:board", valid_records)
        return valid_records
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error fetching board posts: {e}")
        return []

def add_board_post(title: str, content: str, author: str):
    ws = get_board_worksheet()
    if not ws:
        if settings.ENVIRONMENT.lower() != "production":
            logger.debug("Board sheet not accessible")
        return {"error": "Sheet not accessible"}

    try:
        import uuid

        post_id = str(uuid.uuid4())[:8]
        created_at = now_kst().replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")

        row = [post_id, title, content, author, created_at, 0]
        if settings.ENVIRONMENT.lower() != "production":
            logger.debug(f"Appending board post: {row}")
            logger.debug(f"Board post added {post_id}")
        else:
            logger.info(f"Board post added {post_id}")
        ws.append_row(row)
        clear_cache("board") # Invalidate cache
        return {"message": "Post added", "post_id": post_id}
    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.error(f"Error adding board post: {e}")
        else:
            logger.error("Error adding board post")
        return {"error": str(e)}

def update_board_post(post_id: str, title: str, content: str):
    """Update a board post"""
    ws = get_board_worksheet()
    if not ws:
        return {"error": "Sheet not accessible"}

    try:
        cell = ws.find(post_id, in_column=1)
        if not cell:
            return {"error": "Post not found"}

        # Title (Col 2), Content (Col 3)
        ws.update_cell(cell.row, 2, title)
        ws.update_cell(cell.row, 3, content)
        clear_cache("board")
        return {"message": "Post updated"}
    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.error(f"Error updating board post: {e}")
        else:
            logger.error("Error updating board post")
        return {"error": str(e)}

def delete_board_post(post_id: str):
    ws = get_board_worksheet()
    if not ws:
        return {"error": "Sheet not accessible"}

    try:
        cell = ws.find(post_id)
        if cell:
            ws.delete_rows(cell.row)
            clear_cache("board") # Invalidate cache
            return {"message": "Post deleted"}
        return {"error": "Post not found"}
    except SheetUnavailable:
        raise
    except Exception as e:
        if settings.ENVIRONMENT.lower() != "production":
            logger.error(f"Error deleting board post: {e}")
        else:
            logger.error("Error deleting board post")
        return {"error": str(e)}

# =============================
# BIP (Behavior Intervention Plan) Worksheet
# =============================
BIP_EBP_HEADERS = ["PreventionEBP", "TeachingEBP", "ConsequenceEBP", "CrisisEBP"]
BIP_BASE_HEADERS = [
    "StudentCode", "TargetBehavior", "Hypothesis", "Goals",
    "PreventionStrategies", "TeachingStrategies", "ReinforcementStrategies",
    "CrisisPlan", "EvaluationPlan",
    "MedicationStatus", "ReinforcerInfo", "OtherConsiderations",
    "UpdatedAt", "Author",
]
# 학교 BIP 양식(행동중재계획) 칸 + 통합 화면(FBA 보고서·중재 결과 보고서)용 칸. 시트에 없으면 자동으로 덧붙인다.
BIP_FORM_HEADERS = [
    "PlanName", "PlanStart", "PlanEnd", "Teacher", "Gender", "DisabilityType",
    "MedicationYN", "OperationalDefinition", "MeasurementMethod", "SupportTeam",
    "CrisisNotify", "CrisisReturn", "CrisisHome", "HomeSupport",
    "FBAReport", "ProgressReport", "Source",
    # 학교 '행동중재계획서' 양식(2026-2) 칸
    "AuthoredDate", "Antecedents", "Consequences",
    "CrisisS1", "CrisisR1", "CrisisS2", "CrisisR2", "CrisisS3", "CrisisR3", "CrisisS4", "CrisisR4",
    "AdditionalSupport",
]
BIP_REQUIRED_HEADERS = [*BIP_BASE_HEADERS, *BIP_EBP_HEADERS, *BIP_FORM_HEADERS]
BIP_HISTORY_SHEET = "BIP_이력"

def ensure_bip_sheet():
    """Ensure the live BIP sheet can persist every frontend 1~11 field."""
    client = get_sheets_client()
    if not client: return None
    try:
        sheet = open_main_sheet(client)
        try:
            ws = sheet.worksheet("BIP")
            existing_headers = ws.row_values(1)
            missing = [h for h in BIP_REQUIRED_HEADERS if h not in existing_headers]
            if missing:
                required_columns = len(existing_headers) + len(missing)
                if ws.col_count < required_columns:
                    ws.resize(cols=required_columns)
                for i, h in enumerate(missing):
                    ws.update_cell(1, len(existing_headers) + 1 + i, h)
        except gspread.WorksheetNotFound:
            ws = sheet.add_worksheet(title="BIP", rows=300, cols=20)
            ws.append_row(BIP_REQUIRED_HEADERS)
        return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error checking BIP sheet: {e}")
        return None

def exclude_seeded_profile(record: dict) -> dict:
    import json
    try:
        report = json.loads(record.get("ProgressReport") or "{}")
    except (TypeError, ValueError):
        return record
    profile = report.get("profile") if isinstance(report, dict) else None
    if isinstance(profile, dict) and profile.get("source"):
        del report["profile"]
        return {**record, "ProgressReport": json.dumps(report, ensure_ascii=False)}
    return record


def get_bip(student_code: str):
    """Get BIP for a student with caching."""
    clean_code = str(student_code).strip()
    cache_key = f"bip:{clean_code}"
    cached = get_cached(cache_key, ttl=30)  # 서버 인스턴스마다 따로 캐시한다. 길면 다른 교사가 저장한 내용이 늦게 보인다.
    if cached is not None:
        return exclude_seeded_profile(cached)

    ws = ensure_bip_sheet()
    if not ws: return None

    try:
        records = safe_get_all_records(ws)
        for r in records:
            if str(r.get("StudentCode")).strip() == clean_code:
                r = exclude_seeded_profile(r)
                set_cached(cache_key, r)
                return r
        return None
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting BIP: {e}")
        return None

def _archive_bip_row(ws, headers: list, row_index: int) -> dict:
    old = exclude_seeded_profile(dict(zip(headers, ws.row_values(row_index))))
    if not any(str(v).strip() for k, v in old.items() if k != "StudentCode"):
        return old
    sheet = ws.spreadsheet
    try:
        hist = sheet.worksheet(BIP_HISTORY_SHEET)
    except gspread.WorksheetNotFound:
        hist = sheet.add_worksheet(title=BIP_HISTORY_SHEET, rows=200, cols=4)
        hist.append_row(["SavedAt", "StudentCode", "UpdatedAt", "BIP(JSON)"])
    import json
    saved_at = now_kst().strftime("%Y-%m-%d %H:%M")
    hist.append_row([saved_at, old.get("StudentCode", ""), old.get("UpdatedAt", ""), json.dumps(old, ensure_ascii=False)])
    return old


# 행동중재계획마다 따로 쓰는 ProgressReport 칸. 새 계획(planNo가 바뀜)으로 저장할 때는 이전 계획 것을 되살리지 않는다.
PLAN_SCOPED_KEYS = {"decision", "sections", "start", "end", "date", "author", "planStatus", "planKind"}


def _keep_documents(new: dict, old: dict) -> dict:
    """오래된 화면에서 저장해도 시트에만 있는 문서를 지우지 않는다.
    ProgressReport의 문서(학생정보·인수인계·의사결정 등)와 FBA 보고서가 들어온 값에 없거나 비었으면 시트 값을 남긴다."""
    import json
    def load(v):
        try:
            j = json.loads(v) if str(v or "").strip().startswith("{") else {}
            return j if isinstance(j, dict) else {}
        except Exception:
            return {}
    filled = lambda x: bool(x) and (not isinstance(x, dict) or any(str(v).strip() for v in x.values()))
    old = exclude_seeded_profile(old)
    new = exclude_seeded_profile(new)
    o, n = load(old.get("ProgressReport")), load(new.get("ProgressReport"))
    new_plan = str(n.get("planNo") or 1) != str(o.get("planNo") or 1)
    kept = {k: v for k, v in o.items() if filled(v) and not filled(n.get(k)) and not (new_plan and k in PLAN_SCOPED_KEYS)}
    if kept:
        new = {**new, "ProgressReport": json.dumps({**n, **kept}, ensure_ascii=False)}
    if filled(load(old.get("FBAReport"))) and not filled(load(new.get("FBAReport"))):
        new = {**new, "FBAReport": old.get("FBAReport")}
    return new


PLAN_ARCHIVE_SHEET = "BIP_종결계획"
PLAN_ARCHIVE_HEADERS = ["ClosedAt", "StudentCode", "PlanNo", "PlanName", "PlanStart", "PlanEnd", "Decision", "Plan(JSON)"]


def archive_closed_plan(student_code: str, plan: dict) -> dict:
    """종결한 행동중재계획(계획 칸·의사결정·결과 보고서)을 숨김 탭에 덧붙인다. 고치거나 지우지 않는다."""
    import json
    client = get_sheets_client()
    if not client:
        return {"error": "Sheet access failed"}
    sheet = open_main_sheet(client)
    try:
        ws = sheet.worksheet(PLAN_ARCHIVE_SHEET)
    except gspread.WorksheetNotFound:
        ws = sheet.add_worksheet(title=PLAN_ARCHIVE_SHEET, rows=200, cols=len(PLAN_ARCHIVE_HEADERS))
        ws.append_row(PLAN_ARCHIVE_HEADERS)
        try:
            ws.hide()
        except Exception:
            logger.warning("BIP_종결계획 숨기기 실패(무시)", exc_info=True)
    row = [now_kst().strftime("%Y-%m-%d %H:%M"), str(student_code).strip(), str(plan.get("planNo") or ""), plan.get("PlanName", ""),
           plan.get("PlanStart", ""), plan.get("PlanEnd", ""), plan.get("outcome", ""), json.dumps(plan, ensure_ascii=False)]
    ws.append_row(row, value_input_option="RAW")
    invalidate_cache(f"plans:{str(student_code).strip()}")
    return {"message": "saved"}


def list_closed_plans(student_code: str) -> list:
    import json
    clean = str(student_code).strip()
    cached = get_cached(f"plans:{clean}", ttl=30)
    if cached is not None:
        return cached
    client = get_sheets_client()
    if not client:
        return []
    try:
        ws = open_main_sheet(client).worksheet(PLAN_ARCHIVE_SHEET)
    except gspread.WorksheetNotFound:
        return []
    out = []
    for r in safe_get_all_records(ws):
        if str(r.get("StudentCode")).strip() != clean:
            continue
        try:
            plan = json.loads(r.get("Plan(JSON)") or "{}")
        except Exception:
            plan = {}
        out.append({**plan, "closedAt": r.get("ClosedAt", "")})
    out.sort(key=lambda p: int(str(p.get("planNo") or 0) or 0))
    set_cached(f"plans:{clean}", out)
    return out


def save_bip(bip_data: dict):
    """
    Save or Update BIP.
    bip_data must include 'StudentCode'.
    """
    bip_data = exclude_seeded_profile(bip_data)
    ws = ensure_bip_sheet()
    if not ws: return {"error": "Sheet access failed"}

    student_code = bip_data.get("StudentCode")
    if not student_code: return {"error": "StudentCode required"}
    clean_code = str(student_code).strip()

    try:
        cell = ws.find(clean_code, in_column=1)
        headers = ws.row_values(1)
        if cell:
            # 덮어쓰기 전 이전 내용을 BIP_이력 탭에 남긴다(되돌리기용). 시트에만 있는 문서는 지우지 않는다.
            bip_data = _keep_documents(bip_data, _archive_bip_row(ws, headers, cell.row))
        row = [bip_data.get(h, "") for h in headers]

        if cell:
            # 그 자리에서 덮어쓴다. 예전의 '지우고 다시 넣기'는 마지막 줄일 때 넣기가 실패해 줄이 통째로 사라졌다(2026-11-27).
            ws.update(range_name=f"A{cell.row}:{gspread.utils.rowcol_to_a1(cell.row, len(headers))}", values=[row], value_input_option="RAW")
        else:
            # Append
            ws.append_row(row)

        # Targeted invalidation for BIP cache only
        invalidate_cache(f"bip:{clean_code}")
        invalidate_cache("bip:")
        return {"message": "BIP saved successfully"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error saving BIP: {e}")
        return {"error": str(e)}

def add_holiday(date_str, name):
    """Add a holiday to the '날짜 관리' sheet."""
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return {"error": "Sheet not accessible"}

    try:
        sheet = open_main_sheet(client)
        try:
            config_ws = sheet.worksheet("날짜 관리")
        except gspread.WorksheetNotFound:
            # Try creating it if missing
            config_ws = sheet.add_worksheet(title="날짜 관리", rows=100, cols=3)
            config_ws.append_row(["공휴일 날짜 (YYYY-MM-DD)", "공휴일 이름", "비고"])

        # Check if already exists
        existing = config_ws.col_values(1)
        if date_str in existing:
             return {"error": "Holiday already exists on this date"}

        # Append
        config_ws.append_row([date_str, name, "수동 추가됨"])
        clear_cache("holidays") # Clear holidays cache only
        invalidate_cache("config:holidays")  # get_holidays_from_config's actual cache key
        return {"message": f"Holiday {name} ({date_str}) added"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error adding holiday: {e}")
        return {"error": str(e)}

def delete_holiday(date_str):
    """Delete a holiday from the '날짜 관리' sheet by date."""
    client = get_sheets_client()
    if not client or not current_sheet_url():
        return {"error": "Sheet not accessible"}

    try:
        sheet = open_main_sheet(client)
        config_ws = sheet.worksheet("날짜 관리")

        dates = config_ws.col_values(1)
        for i, d in enumerate(dates):
            if d == date_str:
                config_ws.delete_rows(i + 1)  # 1-indexed
                clear_cache("holidays") # Clear holidays cache only
                invalidate_cache("config:holidays")  # get_holidays_from_config's actual cache key
                return {"message": f"Holiday {date_str} deleted"}

        return {"error": "Holiday not found"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error deleting holiday: {e}")
        return {"error": str(e)}


# =============================
# Class Rules & School-wide Token Economy
# =============================
def ensure_class_rules_sheet():
    """Ensure 'ClassRules' sheet exists (학급당 기대행동 1행)."""
    client = get_sheets_client()
    if not client: return None
    try:
        sheet = open_main_sheet(client)
        try:
            ws = sheet.worksheet("ClassRules")
        except gspread.WorksheetNotFound:
            ws = sheet.add_worksheet(title="ClassRules", rows=200, cols=6)
            ws.append_row(["ClassID", "Category", "RuleText", "SourceId", "UpdatedAt", "Author"])
        return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error checking ClassRules sheet: {e}")
        return None

def get_class_rules(class_id: str) -> list:
    ws = ensure_class_rules_sheet()
    if not ws: return []
    clean = str(class_id).strip()
    try:
        records = safe_get_all_records(ws)
        return [r for r in records if str(r.get("ClassID", "")).strip() == clean]
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting class rules: {e}")
        return []

def save_class_rules(class_id: str, rules: list, author: str = ""):
    """rules: [{category, text, source_id}] (학급 기대행동 1개). Replaces all existing rows for this class."""
    ws = ensure_class_rules_sheet()
    if not ws: return {"error": "Sheet access failed"}
    clean = str(class_id).strip()
    try:
        all_values = ws.get_all_values()
        for i in range(len(all_values) - 1, 0, -1):
            if all_values[i] and str(all_values[i][0]).strip() == clean:
                ws.delete_rows(i + 1)
        now = now_kst().strftime("%Y-%m-%d %H:%M")
        for r in rules:
            ws.append_row([clean, r.get("category", ""), r.get("text", ""), str(r.get("source_id", "") or ""), now, author])
        return {"message": "Class rules saved"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error saving class rules: {e}")
        return {"error": str(e)}


TOKEN_BOARD_HEADERS = ["StudentCode", "ClassID", "TokenCount", "ExchangedCount", "UpdatedAt", "Bills", "UsedCount", "Wish"]
TOKENS_PER_BILL = 10   # 100원 토큰 10개 = 1000원 1장
MAX_BILLS = 5          # 학생이 보관할 수 있는 1000원 최대 장수
_token_board_header_ok = False  # 헤더 확인은 프로세스당 한 번만(읽기 할당량 절약)


def ensure_token_board_sheet():
    """Ensure 'TokenBoard' sheet exists (one row per student, running token tally).

    Bills = 보관 중인 1000원권의 발행월 목록("2026-09,2026-10"), UsedCount = 누적 사용 장수.
    예전 5열 시트는 헤더만 뒤에 덧붙여 확장한다(기존 행은 그대로 둔다).
    """
    client = get_sheets_client()
    if not client: return None
    try:
        sheet = open_main_sheet(client)
        try:
            ws = sheet.worksheet("TokenBoard")
        except gspread.WorksheetNotFound:
            ws = sheet.add_worksheet(title="TokenBoard", rows=300, cols=len(TOKEN_BOARD_HEADERS))
            ws.append_row(TOKEN_BOARD_HEADERS)
            return ws
        global _token_board_header_ok
        if _token_board_header_ok:
            return ws
        header = ws.row_values(1)
        if header[:len(TOKEN_BOARD_HEADERS)] != TOKEN_BOARD_HEADERS:
            if ws.col_count < len(TOKEN_BOARD_HEADERS):
                ws.add_cols(len(TOKEN_BOARD_HEADERS) - ws.col_count)
            ws.update(range_name="A1", values=[TOKEN_BOARD_HEADERS])
        _token_board_header_ok = True
        return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error checking TokenBoard sheet: {e}")
        return None


def parse_token_board_row(r: dict) -> dict:
    """시트 한 행 → 토큰판 상태. UsedCount가 빈 행은 확장 전 기록이므로
    누적 교환 장수(최대 5장)를 마지막 수정월 발행분으로 보관 중인 것으로 본다."""
    def _int(v):
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0
    token_count = _int(r.get("TokenCount"))
    exchanged = _int(r.get("ExchangedCount"))
    used_raw = str(r.get("UsedCount", "")).strip()
    if used_raw == "":
        month = str(r.get("UpdatedAt", ""))[:7] or now_kst().strftime("%Y-%m")
        bills = [month] * min(exchanged, MAX_BILLS)
        used = 0
    else:
        bills = [b.strip() for b in str(r.get("Bills", "")).split(",") if b.strip()][:MAX_BILLS]
        used = _int(used_raw)
    return {
        "token_count": min(max(token_count, 0), TOKENS_PER_BILL),
        "exchanged_count": exchanged,
        "bills": bills,
        "used_count": used,
        "wish": str(r.get("Wish", "") or ""),
    }


def get_token_board(class_id: str) -> list:
    ws = ensure_token_board_sheet()
    if not ws: return []
    clean = str(class_id).strip()
    try:
        records = safe_get_all_records(ws)
        return [r for r in records if str(r.get("ClassID", "")).strip() == clean]
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting token board: {e}")
        return []


def _update_token_board(student_code: str, class_id: str, mutate):
    """학생 한 명의 토큰판 행을 읽어 mutate(state)로 바꾼 뒤 그 행만 덮어쓴다."""
    ws = ensure_token_board_sheet()
    if not ws: return {"error": "Sheet access failed"}
    clean_code = str(student_code).strip()
    clean_class = str(class_id).strip()
    try:
        records = safe_get_all_records(ws)
        row_idx, state = None, parse_token_board_row({})
        for i, r in enumerate(records):
            if str(r.get("StudentCode", "")).strip() == clean_code:
                row_idx, state = i + 2, parse_token_board_row(r)
                break

        extra = mutate(state) or {}
        if "error" in extra:
            return extra
        row = [
            clean_code, clean_class, state["token_count"], state["exchanged_count"],
            now_kst().strftime("%Y-%m-%d %H:%M"), ",".join(state["bills"]), state["used_count"], state["wish"],
        ]
        if row_idx:
            ws.update(range_name=f"A{row_idx}", values=[row])
        else:
            ws.append_row(row)
        return {"student_code": clean_code, **state, **extra}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error updating token board: {e}")
        return {"error": str(e)}


def _convert_full_board(state: dict) -> int:
    """토큰 10개가 찼고 지갑(최대 5장)에 자리가 있으면 1000원 1장으로 바꾼다."""
    if state["token_count"] >= TOKENS_PER_BILL and len(state["bills"]) < MAX_BILLS:
        state["token_count"] = 0
        state["bills"].append(now_kst().strftime("%Y-%m"))
        state["exchanged_count"] += 1
        return 1
    return 0


def award_token(student_code: str, class_id: str, category: str, delta: int, author: str = ""):
    """
    100원 토큰을 delta개 지급(음수면 정정)한다. 10개가 모이면 1000원 1장으로 자동 교환하되,
    1000원을 이미 5장 보관 중이면 토큰판을 10개 찬 상태로 두고 사용할 때 교환한다.
    """
    def mutate(state):
        if delta > 0 and state["token_count"] >= TOKENS_PER_BILL:
            return {"error": "토큰판이 가득 찼습니다. 1000원을 먼저 사용해 주세요.", "status": 409}
        state["token_count"] = min(max(0, state["token_count"] + delta), TOKENS_PER_BILL)
        exchanged_now = _convert_full_board(state)
        return {"exchanged_now": exchanged_now, "wallet_full": state["token_count"] >= TOKENS_PER_BILL}

    result = _update_token_board(student_code, class_id, mutate)
    if "error" not in result:
        log_token_award(str(student_code).strip(), str(class_id).strip(), category, delta, author)
    return result


def use_bill(student_code: str, class_id: str, author: str = "", index: int = 0):
    """보관 중인 1000원 1장(index번째, 범위 밖이면 가장 먼저 발행된 것)을 사용 처리하고 누적 사용 장수를 올린다."""
    def mutate(state):
        if not state["bills"]:
            return {"error": "사용할 1000원이 없습니다.", "status": 409}
        state["bills"].pop(index if 0 <= index < len(state["bills"]) else 0)
        state["used_count"] += 1
        return {"exchanged_now": _convert_full_board(state)}

    result = _update_token_board(student_code, class_id, mutate)
    if "error" not in result:
        log_token_award(str(student_code).strip(), str(class_id).strip(), "1000원 사용", -TOKENS_PER_BILL, author)
    return result


def set_token_wish(student_code: str, class_id: str, wish: str):
    """토큰판의 '내가 원하는 것은' 칸(학생이 고른 강화제)을 저장한다."""
    def mutate(state):
        state["wish"] = str(wish or "").strip()[:40]
    return _update_token_board(student_code, class_id, mutate)


def ensure_token_log_sheet():
    """Ensure 'TokenLog' sheet exists (award history for accountability)."""
    client = get_sheets_client()
    if not client: return None
    try:
        sheet = open_main_sheet(client)
        try:
            ws = sheet.worksheet("TokenLog")
        except gspread.WorksheetNotFound:
            ws = sheet.add_worksheet(title="TokenLog", rows=1000, cols=7)
            ws.append_row(["Date", "StudentCode", "ClassID", "Category", "Delta", "Author", "CreatedAt"])
        return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error checking TokenLog sheet: {e}")
        return None

def log_token_award(student_code: str, class_id: str, category: str, delta: int, author: str = ""):
    ws = ensure_token_log_sheet()
    if not ws: return
    try:
        now = now_kst()
        ws.append_row([now.strftime("%Y-%m-%d"), str(student_code).strip(), str(class_id).strip(), category, delta, author, now.strftime("%Y-%m-%d %H:%M:%S")])
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error logging token award: {e}")

def get_token_log(class_id: str = None, student_code: str = None, limit: int = 50) -> list:
    ws = ensure_token_log_sheet()
    if not ws: return []
    try:
        records = safe_get_all_records(ws)
        if class_id:
            records = [r for r in records if str(r.get("ClassID", "")).strip() == str(class_id).strip()]
        if student_code:
            records = [r for r in records if str(r.get("StudentCode", "")).strip() == str(student_code).strip()]
        return records[-limit:][::-1]
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting token log: {e}")
        return []


# =============================
# 표적행동(문제행동/목표행동) 데이터 관리
# 담임교사가 직접 정의한 개별 학생의 표적행동을 BIP 적용기간 동안 추적한다.
# CICODaily(Tier2 고정 카드형 목표행동)와는 별개 기능 — 여기는 Tier3 개별 학생이
# 자유롭게 정의하는 행동을 다룬다.
# =============================
def ensure_target_behavior_sheet():
    """Ensure 'TargetBehaviors' sheet exists (one row per defined target behavior)."""
    client = get_sheets_client()
    if not client: return None
    try:
        sheet = _with_retry(lambda: open_main_sheet(client))
        try:
            ws = _with_retry(lambda: sheet.worksheet("TargetBehaviors"), stop_on=(gspread.WorksheetNotFound,))
        except gspread.WorksheetNotFound:
            ws = sheet.add_worksheet(title="TargetBehaviors", rows=500, cols=11)
            ws.append_row(["BehaviorID", "StudentCode", "Type", "Definition", "MeasurementType", "Baseline", "BIPStartDate", "BIPEndDate", "Status", "Author", "CreatedAt"])
        return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error checking TargetBehaviors sheet: {e}")
        return None


def _ensure_uuid_header(ws):
    """개별 행을 편집·삭제하려면 안정적인 식별자가 필요한데, 이 시트들은 만들어질 때
    UUID 컬럼이 없었을 수 있다(신규 기능이라 기존 헤더가 고정됨). 헤더에 UUID가 없으면
    마지막 열에 한 번만 추가한다 — MeetingNotes 시트가 이미 쓰는 패턴과 동일."""
    headers = ws.row_values(1)
    if "UUID" not in headers:
        col = len(headers) + 1
        # 탭이 머리글 수만큼만 열을 가진 경우 칸이 없어 쓰기가 실패했다(400 exceeds grid limits)
        # → 탭을 못 열어 측정값·실행충실도 저장이 모두 막혔다. 열을 먼저 늘린다.
        if col > ws.col_count:
            ws.add_cols(col - ws.col_count)
        # 예전 행도 수정·삭제할 수 있게 UUID를 함께 채운다
        n = len(ws.col_values(1))
        values = [["UUID"]] + [[str(uuid.uuid4())] for _ in range(n - 1)]
        ws.update(range_name=gspread.utils.rowcol_to_a1(1, col), values=values)


def ensure_target_behavior_data_sheet():
    """Ensure 'TargetBehaviorData' sheet exists (periodic measurement points)."""
    client = get_sheets_client()
    if not client: return None
    try:
        sheet = _with_retry(lambda: open_main_sheet(client))
        try:
            ws = _with_retry(lambda: sheet.worksheet("TargetBehaviorData"), stop_on=(gspread.WorksheetNotFound,))
            _ensure_uuid_header(ws)
        except gspread.WorksheetNotFound:
            ws = sheet.add_worksheet(title="TargetBehaviorData", rows=2000, cols=6)
            ws.append_row(["BehaviorID", "Date", "Value", "RecordedBy", "Memo", "UUID"])
        return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error checking TargetBehaviorData sheet: {e}")
        return None


def ensure_target_behavior_fidelity_sheet():
    """Ensure 'TargetBehaviorFidelity' sheet exists (periodic O/X intervention check-ins)."""
    client = get_sheets_client()
    if not client: return None
    try:
        sheet = _with_retry(lambda: open_main_sheet(client))
        try:
            ws = _with_retry(lambda: sheet.worksheet("TargetBehaviorFidelity"), stop_on=(gspread.WorksheetNotFound,))
            _ensure_uuid_header(ws)
        except gspread.WorksheetNotFound:
            ws = sheet.add_worksheet(title="TargetBehaviorFidelity", rows=2000, cols=6)
            ws.append_row(["BehaviorID", "Date", "Implemented", "Memo", "RecordedBy", "UUID"])
        return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error checking TargetBehaviorFidelity sheet: {e}")
        return None


def get_target_behaviors(student_code: str) -> list:
    ws = ensure_target_behavior_sheet()
    if not ws: return []
    clean = str(student_code).strip()
    try:
        records = safe_get_all_records(ws)
        # 삭제한 표적행동은 행을 남기고(되돌릴 수 있게) 목록에서만 뺀다
        # 시트가 숫자만 든 칸(정의 '1', 기저선 3 등)을 숫자로 돌려주면 화면의 문자열 처리가 깨진다 → 모두 글자로
        return [{k: str(v) for k, v in r.items()} for r in records
                if str(r.get("StudentCode", "")).strip() == clean and str(r.get("Status", "")).strip() != "삭제"]
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting target behaviors: {e}")
        return []


def create_target_behavior(data: dict) -> dict:
    ws = ensure_target_behavior_sheet()
    if not ws: return {"error": "Sheet access failed"}
    try:
        import uuid
        behavior_id = str(uuid.uuid4())[:8]
        now = now_kst().strftime("%Y-%m-%d %H:%M")
        row = [
            behavior_id,
            str(data.get("student_code", "")).strip(),
            data.get("type", "문제행동"),
            data.get("definition", ""),
            data.get("measurement_type", "빈도"),
            data.get("baseline", ""),
            data.get("bip_start_date", ""),
            data.get("bip_end_date", ""),
            "진행중",
            data.get("author", ""),
            now,
        ]
        ws.append_row(row)
        return {"behavior_id": behavior_id, "message": "Target behavior created"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error creating target behavior: {e}")
        return {"error": str(e)}


def update_target_behavior_status(behavior_id: str, status: str) -> dict:
    """status: '진행중' | '종료'"""
    ws = ensure_target_behavior_sheet()
    if not ws: return {"error": "Sheet access failed"}
    try:
        all_vals = ws.get_all_values()
        if len(all_vals) < 2:
            return {"error": "Not found"}
        headers = all_vals[0]
        id_idx = headers.index("BehaviorID")
        status_idx = headers.index("Status")
        for i, row in enumerate(all_vals[1:]):
            if row[id_idx] == behavior_id:
                ws.update_cell(i + 2, status_idx + 1, status)
                return {"message": "Status updated", "status": status}
        return {"error": "Behavior ID not found"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error updating target behavior status: {e}")
        return {"error": str(e)}


def delete_target_behavior(behavior_id: str, student_code: str) -> dict:
    """표적행동 삭제: 행은 지우지 않고 Status='삭제'로 바꾼다. 측정·실행 기록도 그대로 남는다.
    다른 학생의 표적행동을 지우지 않도록 학생코드가 맞을 때만 바꾼다."""
    ws = ensure_target_behavior_sheet()
    if not ws: return {"error": "Sheet access failed"}
    all_vals = ws.get_all_values()
    if len(all_vals) < 2:
        return {"error": "Behavior ID not found"}
    headers = all_vals[0]
    id_idx, code_idx, status_idx = headers.index("BehaviorID"), headers.index("StudentCode"), headers.index("Status")
    for i, row in enumerate(all_vals[1:]):
        if row[id_idx] == behavior_id and str(row[code_idx]).strip() == str(student_code).strip():
            ws.update_cell(i + 2, status_idx + 1, "삭제")
            return {"message": "Deleted", "behavior_id": behavior_id}
    return {"error": "Behavior ID not found"}


def add_target_behavior_data(behavior_id: str, date_str: str, value: str, recorded_by: str = "", memo: str = "") -> dict:
    ws = ensure_target_behavior_data_sheet()
    if not ws: return {"error": "Sheet access failed"}
    try:
        import uuid
        row_uuid = str(uuid.uuid4())
        ws.append_row([behavior_id, date_str, value, recorded_by, memo, row_uuid])
        return {"message": "Data point recorded", "uuid": row_uuid}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error adding target behavior data: {e}")
        return {"error": str(e)}


def get_target_behavior_data(behavior_id: str) -> list:
    ws = ensure_target_behavior_data_sheet()
    if not ws: return []
    try:
        records = safe_get_all_records(ws)
        return [r for r in records if str(r.get("BehaviorID", "")).strip() == str(behavior_id).strip()]
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting target behavior data: {e}")
        return []


def _update_row_by_uuid(ws, row_uuid: str, updates: dict) -> dict:
    """UUID로 행을 찾아 updates에 담긴 {헤더명: 값}만 갱신한다. 과거 행에 UUID가 없으면 못 찾는다."""
    all_vals = ws.get_all_values()
    if len(all_vals) < 2:
        return {"error": "Not found"}
    headers = all_vals[0]
    try:
        uuid_idx = headers.index("UUID")
    except ValueError:
        return {"error": "UUID column missing"}
    for i, row in enumerate(all_vals[1:]):
        if uuid_idx < len(row) and row[uuid_idx] == row_uuid:
            cells = []
            for header, value in updates.items():
                if header in headers:
                    cells.append(gspread.Cell(row=i + 2, col=headers.index(header) + 1, value=str(value)))
            if cells:
                ws.update_cells(cells)
            return {"message": "Updated"}
    return {"error": "UUID not found"}


def _delete_row_by_uuid(ws, row_uuid: str) -> dict:
    all_vals = ws.get_all_values()
    if len(all_vals) < 2:
        return {"error": "Not found"}
    headers = all_vals[0]
    try:
        uuid_idx = headers.index("UUID")
    except ValueError:
        return {"error": "UUID column missing"}
    for i, row in enumerate(all_vals[1:]):
        if uuid_idx < len(row) and row[uuid_idx] == row_uuid:
            ws.delete_rows(i + 2)
            return {"message": "Deleted"}
    return {"error": "UUID not found"}


def update_target_behavior_data(row_uuid: str, date_str: str = None, value: str = None, memo: str = None) -> dict:
    ws = ensure_target_behavior_data_sheet()
    if not ws: return {"error": "Sheet access failed"}
    updates = {}
    if date_str is not None: updates["Date"] = date_str
    if value is not None: updates["Value"] = value
    if memo is not None: updates["Memo"] = memo
    return _update_row_by_uuid(ws, row_uuid, updates)


def delete_target_behavior_data(row_uuid: str) -> dict:
    ws = ensure_target_behavior_data_sheet()
    if not ws: return {"error": "Sheet access failed"}
    return _delete_row_by_uuid(ws, row_uuid)


def add_target_behavior_fidelity(behavior_id: str, date_str: str, implemented: str, memo: str = "", recorded_by: str = "") -> dict:
    ws = ensure_target_behavior_fidelity_sheet()
    if not ws: return {"error": "Sheet access failed"}
    try:
        import uuid
        row_uuid = str(uuid.uuid4())
        ws.append_row([behavior_id, date_str, implemented, memo, recorded_by, row_uuid])
        return {"message": "Fidelity check-in recorded", "uuid": row_uuid}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error adding target behavior fidelity: {e}")
        return {"error": str(e)}


def get_target_behavior_fidelity(behavior_id: str) -> list:
    ws = ensure_target_behavior_fidelity_sheet()
    if not ws: return []
    try:
        records = safe_get_all_records(ws)
        return [r for r in records if str(r.get("BehaviorID", "")).strip() == str(behavior_id).strip()]
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting target behavior fidelity: {e}")
        return []


def update_target_behavior_fidelity(row_uuid: str, date_str: str = None, implemented: str = None, memo: str = None) -> dict:
    ws = ensure_target_behavior_fidelity_sheet()
    if not ws: return {"error": "Sheet access failed"}
    updates = {}
    if date_str is not None: updates["Date"] = date_str
    if implemented is not None: updates["Implemented"] = implemented
    if memo is not None: updates["Memo"] = memo
    return _update_row_by_uuid(ws, row_uuid, updates)


def delete_target_behavior_fidelity(row_uuid: str) -> dict:
    ws = ensure_target_behavior_fidelity_sheet()
    if not ws: return {"error": "Sheet access failed"}
    return _delete_row_by_uuid(ws, row_uuid)


# ── 무발생 기록: "이 날은 위기행동이 없었다"고 교사가 확인한 날 ─────────────────────────
# 위기행동 기록은 일이 생겼을 때만 남아서, '없었음'과 '기록 안 함'을 구분할 수 없다. 학생코드·날짜만 저장한다(이름 없음).
NO_INCIDENT_SHEET = "NoIncidentDays"


def ensure_no_incident_sheet():
    client = get_sheets_client()
    if not client: return None
    try:
        sheet = _with_retry(lambda: open_main_sheet(client))
        try:
            return _with_retry(lambda: sheet.worksheet(NO_INCIDENT_SHEET), stop_on=(gspread.WorksheetNotFound,))
        except gspread.WorksheetNotFound:
            ws = sheet.add_worksheet(title=NO_INCIDENT_SHEET, rows=2000, cols=5)
            ws.append_row(["StudentCode", "Date", "RecordedBy", "UUID", "Type"])
            return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error checking {NO_INCIDENT_SHEET} sheet: {e}")
        return None


ABSENT = "결석"  # 위기행동_없음 탭 Type 칸: 비어 있으면 '위기행동 없음', '결석'이면 결석한 날(2026-11-28)


def get_day_marks(student_code: str) -> dict:
    """{날짜: '' 또는 '결석'} — 위기행동 없음·결석으로 확인한 날."""
    ws = ensure_no_incident_sheet()
    if not ws: return {}
    clean = str(student_code).strip()
    try:
        return {str(r.get("Date", "")).strip(): str(r.get("Type", "") or "").strip()
                for r in safe_get_all_records(ws)
                if str(r.get("StudentCode", "")).strip() == clean and str(r.get("Date", "")).strip()}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error getting no-incident dates: {e}")
        return {}


def get_no_incident_dates(student_code: str) -> list:
    """위기행동이 없었던 날만(결석한 날은 빼고)."""
    return sorted(d for d, t in get_day_marks(student_code).items() if t != ABSENT)


def add_no_incident_dates(student_code: str, dates: list, recorded_by: str = "", kind: str = "") -> dict:
    """이미 표시한 날짜(없음·결석 모두)는 건너뛰고 새 날짜만 한 번에 추가한다. kind='결석'이면 결석한 날."""
    ws = ensure_no_incident_sheet()
    if not ws: return {"error": "Sheet access failed"}
    try:
        import uuid
        have = set(get_day_marks(student_code))
        new = [d for d in dates if d not in have]
        if new:
            if kind and "Type" not in ws.row_values(1):  # 예전 탭(4칸)에 Type 칸을 더한다
                if ws.col_count < 5:
                    ws.resize(cols=5)
                ws.update_cell(1, 5, "Type")
            ws.append_rows([[str(student_code).strip(), d, recorded_by, str(uuid.uuid4())] + ([kind] if kind else []) for d in new])
        return {"added": new, "existing": [d for d in dates if d in have]}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error adding no-incident dates: {e}")
        return {"error": str(e)}


def delete_no_incident_date(student_code: str, date_str: str) -> dict:
    ws = ensure_no_incident_sheet()
    if not ws: return {"error": "Sheet access failed"}
    try:
        vals = ws.get_all_values()
        clean = str(student_code).strip()
        rows = [i + 2 for i, r in enumerate(vals[1:]) if len(r) > 1 and r[0].strip() == clean and r[1].strip() == date_str]
        for n in sorted(rows, reverse=True):
            ws.delete_rows(n)
        return {"deleted": len(rows)} if rows else {"error": "Not found"}
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error deleting no-incident date: {e}")
        return {"error": str(e)}


if __name__ == "__main__":
    # _with_retry 자가 점검 — 재시도 후 성공, stop_on 즉시 재발생 두 경로만 확인.
    calls = {"n": 0}
    def flaky():
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("transient")
        return "ok"
    assert _with_retry(flaky, retries=3, delay=0) == "ok"
    assert calls["n"] == 2

    class NotFound(Exception):
        pass
    stop_calls = {"n": 0}
    def always_not_found():
        stop_calls["n"] += 1
        raise NotFound("missing")
    try:
        _with_retry(always_not_found, retries=3, delay=0, stop_on=(NotFound,))
        raise AssertionError("expected NotFound to propagate")
    except NotFound:
        pass
    assert stop_calls["n"] == 1, "stop_on 예외는 재시도 없이 즉시 다시 던져야 한다"

    logger.warning("_with_retry self-check OK")


# =============================
# 결재 단계 기록 (Approvals 탭) — Log_Main 열 구조를 바꾸지 않고 Log_ID 로 연결한다.
# 행은 추가만 한다(누가·언제 눌렀는지 이력 보존). 같은 Log_ID·단계의 마지막 행이 현재 상태다.
# =============================
APPROVAL_STEPS = ["담당자확인", "교감확인", "학교장확인", "학교장보고요청"]
# 보고서는 이 셋이 모두(순서 무관) 확인되어야 결재 완료다
FINAL_STEPS = ["담당자확인", "교감확인", "학교장확인"]


# '데이터만 입력'(보고서 없는 기록)은 담당자확인 하나로 결재 완료다
DATA_STEPS = ["담당자확인"]


def required_steps(is_report: bool = True) -> List[str]:
    return FINAL_STEPS if is_report else DATA_STEPS


def is_fully_signed(signed: Optional[Dict[str, Any]], is_report: bool = True) -> bool:
    return all(s in (signed or {}) for s in required_steps(is_report))
APPROVAL_HEADERS = ["Log_ID", "Step", "Action", "By", "At", "Memo"]


def ensure_approvals_sheet():
    client = get_sheets_client()
    if not client:
        return None
    try:
        sheet = open_main_sheet(client)
        try:
            return sheet.worksheet("Approvals")
        except gspread.WorksheetNotFound:
            ws = sheet.add_worksheet(title="Approvals", rows=1000, cols=len(APPROVAL_HEADERS))
            ws.append_row(APPROVAL_HEADERS)
            return ws
    except SheetUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error checking Approvals sheet: {e}")
        return None


def fetch_approval_states(force_refresh: bool = False) -> Dict[str, Dict[str, dict]]:
    """{Log_ID: {단계: {"by","at","memo"}}} — 취소된 단계는 빠진다."""
    if not force_refresh:
        cached = get_cached("approvals:states", ttl=60)
        if cached is not None:
            return cached
    ws = ensure_approvals_sheet()
    states: Dict[str, Dict[str, dict]] = {}
    if ws:
        for r in safe_get_all_records(ws):
            log_id, step = str(r.get("Log_ID", "")).strip(), str(r.get("Step", "")).strip()
            if not log_id or step not in APPROVAL_STEPS:
                continue
            if str(r.get("Action", "")).strip() == "취소":
                states.get(log_id, {}).pop(step, None)
            else:
                states.setdefault(log_id, {})[step] = {"by": str(r.get("By", "")), "at": str(r.get("At", "")), "memo": str(r.get("Memo", ""))}
    set_cached("approvals:states", states)
    return states


def append_approval_rows(rows: List[list]) -> None:
    """[Log_ID, Step, Action, By, At, Memo] 행을 한 번에 추가한다."""
    ws = ensure_approvals_sheet()
    if not ws:
        raise RuntimeError("Approvals 탭에 접근할 수 없습니다")
    ws.append_rows(rows, value_input_option="RAW")
    invalidate_cache("approvals:")


def add_approval_step(log_id: str, step: str, by: str, cancel: bool = False, memo: str = "") -> None:
    append_approval_rows([[log_id, step, "취소" if cancel else "확인", by,
                           now_kst().replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"), memo]])


# Today 화면 신호의 '확인 완료'도 같은 탭에 Step='Today확인'으로 남긴다(Log_ID 칸 = 신호 ID).
# 신호 ID에는 근거가 된 마지막 기록 날짜가 들어 있어, 새 기록이 생기면 새 신호로 다시 뜬다.
TODAY_ACK_STEP = "Today확인"


def fetch_today_acks() -> set:
    cached = get_cached("approvals:today", ttl=60)
    if cached is not None:
        return cached
    ws = ensure_approvals_sheet()
    acks = {str(r.get("Log_ID", "")).strip() for r in (safe_get_all_records(ws) if ws else [])
            if str(r.get("Step", "")).strip() == TODAY_ACK_STEP}
    set_cached("approvals:today", acks)
    return acks


_PRIOR_DAILY_CACHE: Dict[str, Any] = {"at": 0.0, "data": {}}


def fetch_prior_daily_totals(ttl: int = 1800) -> Dict[str, int]:
    """폐기된 이전 학년도의 날짜별 전체 위기행동 건수 {'YYYY-MM-DD': n}.
    숨김 탭 '학년도_요약'의 '일별전체' 행에서 읽는다(학생·학급 정보 없는 학교 전체 합계).
    연도 비교 차트·브리핑의 '작년 같은 기간'이 원자료 없이도 계속 동작하게 한다."""
    import time
    now = time.time()
    if now - _PRIOR_DAILY_CACHE["at"] < ttl:
        return _PRIOR_DAILY_CACHE["data"]
    out: Dict[str, int] = {}
    try:
        ws = get_main_worksheet()
        if ws is not None:
            for r in ws.spreadsheet.worksheet("학년도_요약").get_all_values()[1:]:
                if len(r) >= 5 and r[2] == "일별전체":
                    try:
                        out[r[3]] = int(r[4])
                    except ValueError:
                        pass
    except Exception as e:  # 탭이 없거나 읽기 실패 → 비교만 빠지고 나머지는 정상
        logger.warning(f"학년도_요약 읽기 실패: {e}")
        return _PRIOR_DAILY_CACHE["data"]
    _PRIOR_DAILY_CACHE.update(at=now, data=out)
    return out
