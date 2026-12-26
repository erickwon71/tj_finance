"""
보고서 파일 다운로더
Step 3: download_tasks 테이블의 pending/failed 건을 순서대로 처리

처리 흐름:
  1. DART document.xml API → ZIP 다운로드
  2. ZIP 압축 해제 → 파일 유형 분류 (xml > pdf > html > hwp > zip)
  3. raw_report/{market}/{corp_code}_{corp_name}/{report_type}/{fiscal_year}/ 에 저장
  4. download_tasks 상태 업데이트

DART 제출 형식:
  - ~2023: PDF 또는 HWP 위주
  - 2024~: iXBRL(.xml) 위주 — 분기/반기보고서는 사실상 전면 전환됨
    (XML 안에 HTML + XBRL 태그가 내장된 인라인 XBRL 형식)

파일 우선순위: xml > xbrl > pdf > html > hwp > zip
  - DART XML(dart4.xsd)은 XBRL ACODE 속성이 내장된 정형 데이터 → 파싱 정확도 최고
  - PDF는 XML이 없을 때만 사용 (구형 문서용 폴백)

재시작 안전성:
  - completed 건은 완전히 건너뜀
  - downloading 상태로 남아있는 건(이전 크래시)은 pending으로 리셋 후 재처리
"""
import io
import shutil
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from loguru import logger
from sqlalchemy import func, select, update, or_

from collector.config import (
    RAW_REPORT_DIR, TMP_DIR,
    MAX_DOWNLOAD_ATTEMPTS, MIN_DOWNLOAD_INTERVAL,
)

# ★2026-08-19 정책(사용자 결정, P2-2 8월 반기보고서 마감몰림 조사 후속) — document.xml 만
# "정상 등록"으로 인정한다. [014](document.xml 아직 없음) 시 더 이상 즉시 xbrl_instance/
# legacy 폴백을 자동으로 타지 않고, 최장 아래 기간 동안 매일 document.xml 만 계속 재시도한다
# (DART 가 결국 올린다는 것을 15/15 표본으로 실측 확인함 — docs 메모리 참고). 30일부터는
# 7일 간격으로 로그에 눈에 띄는 알림을 남겨 사람이 판단할 수 있게 한다. 2개월을 넘겨도
# 자동으로 다른 형식으로 대체하지 않는다 — 그 시점 판단은 사람의 몫(수동으로
# `_try_xbrl_instance_fallback`/`_try_legacy_fallback` 을 호출하는 것은 여전히 가능,
# 자동 배선만 끊었다).
XML_PENDING_ALERT_START_DAYS    = 30  # 이 날짜부터 알림 시작
XML_PENDING_ALERT_INTERVAL_DAYS = 7   # 알림 반복 간격
XML_PENDING_ESCALATE_DAYS       = 60  # 이 날짜부터 알림 표시를 강조(자동 동작 변화는 없음)
# ★2026-10-10 정책(사용자 결정, docs/plans/viewer_xml_source_policy_2026-10-10.md) — 대기 중에는
# 웹뷰 인쇄본으로 만든 XML 로 계층2 를 적재하고, document.xml 재시도는 대기 시작 후 180일까지만
# 한다(그 뒤로는 웹뷰 출처로 확정). 원본 XML 이 올라오면 자동 재적재(layer2_reload_pending).
from collector.viewer_source import RETRY_DAYS as _VIEWER_RETRY_DAYS
from collector.dart_client import DartClient, DartApiError
from collector.rate_limiter import DailyQuotaReached


class DartApiQuotaError(DailyQuotaReached):
    """DART API 일일 사용량 소진 (서버 오류코드 020) — 즉시 종료 신호.

    클라이언트 측 호출 한도(DailyQuotaReached)와 동일한 처리 경로로 다룬다.
    """
from collector.db import get_session
from collector.models import Corporation, Filing, DownloadTask, CollectionRun


# ── 파일 확장자 우선순위 ─────────────────────────────────────────────
# xml/xbrl 최우선: DART XML(dart4.xsd)은 XBRL ACODE 속성이 내장된 정형 데이터.
#   파서가 계정과목을 ACODE로 직접 추출 → PDF 파싱 복잡도 80% 제거.
# pdf 폴백: XML이 없는 구형 문서(~2020년 이전)용.
_EXT_PRIORITY = [".xml", ".xbrl", ".pdf", ".html", ".htm", ".hwp", ".zip"]

# 여러 개일 때 가장 큰 파일(본문)을 선택할 확장자
_PICK_LARGEST_EXTS = {".pdf", ".xml", ".xbrl"}

# 재무제표가 담긴 PDF를 식별하는 파일명 키워드 (구형 DART ZIP 대응)
# 우선순위 순서대로: 재무 관련 키워드 → 가장 큰 파일(폴백)
_FINANCIAL_PDF_KEYWORDS = [
    '재무제표', '재무상태표', '손익계산서', '현금흐름표',
    'financial', '결산', '별첨재무', '첨부재무',
]


def _pick_best_pdf(candidates: list) -> "zipfile.ZipInfo":
    """
    ZIP 내 PDF 파일이 여러 개일 때 재무제표가 있을 가능성이 높은 파일 선택.

    선택 기준 (우선순위):
      1. 재무제표 키워드가 파일명에 포함된 파일 (첫 번째 매칭)
      2. 없으면 가장 큰 파일 (메인 보고서 본문일 가능성 높음)
    """
    for kw in _FINANCIAL_PDF_KEYWORDS:
        for info in candidates:
            if kw in info.filename:
                logger.debug(
                    f"  PDF 키워드 선택 [{kw}]: {info.filename} "
                    f"({info.file_size / 1024:.0f} KB)"
                )
                return info
    # 폴백: 가장 큰 파일
    return max(candidates, key=lambda i: i.file_size)


def _pick_body_by_filename(candidates: list, rcept_no: str) -> Optional["zipfile.ZipInfo"]:
    """R96(2026-09-12) — DART `document.xml` ZIP의 파일명 규칙: **본문**(사업/분기/
    반기보고서)은 접미사 없이 `{접수번호}.xml`, **첨부**(감사보고서 등)는 `_{ACODE}`
    접미사가 붙는다(실측: `20150930000130.xml`=본문 vs `20150930000130_00760.xml`
    =감사보고서). 이름으로 확정 가능하면 크기 비교보다 이걸 우선한다 — 실측 확정:
    양지사(00139685)/티로보틱스(00867098) 2건은 첨부(감사보고서)가 본문보다 바이트가
    더 커서(각각 354,948>342,379 / 503,797>313,936) `max(file_size)` 폴백이 본문
    대신 첨부를 골랐다(`assign_tables_to_dart_sections`가 "2.연결재무제표"/"4.재무
    제표" 섹션을 못 찾아 report_lines 0행 → `docs/PARSING_RULES.md` R96)."""
    exact = f"{rcept_no}.xml"
    for info in candidates:
        # ZipInfo.filename 은 종종 선행 "/" 가 붙는다(실측: "/20150930000130.xml").
        if info.filename.lstrip("/") == exact:
            return info
    return None


def _pick_best_file_by_size(zf: zipfile.ZipFile, rcept_no: str) -> Optional[zipfile.ZipInfo]:
    """
    ZIP 내에서 우선순위에 따라 최적 파일 선택.

    - xml / xbrl: **파일명이 `{접수번호}.xml`(첨부 접미사 없음)이면 그것을 본문으로
      우선 채택**(R96) — 없으면(구형/미확인 명명) 기존대로 가장 큰 파일로 폴백.
    - pdf: 여러 개면 재무제표 키워드 우선, 없으면 가장 큰 파일
    - html / hwp / zip: 첫 번째 매칭
    ZIP에 아무것도 없으면 None 반환 → 호출부에서 'skipped' 처리.

    비고: 현재 ZIP 한 개당 파일 한 개만 저장 (DownloadTask 1:1 구조).
          재무제표가 여러 별첨 PDF에 분산된 경우 주 파일만 저장되며,
          나머지는 파싱 대상에서 제외됨 (구형 2000~2005년 보고서 일부 해당).
    """
    infos = zf.infolist()
    for ext in _EXT_PRIORITY:
        candidates = [i for i in infos if i.filename.lower().endswith(ext)]
        if candidates:
            if ext == ".pdf":
                if len(candidates) > 1:
                    logger.debug(
                        f"  ZIP 내 PDF {len(candidates)}개 발견 → "
                        f"재무제표 키워드 우선 선택"
                    )
                return _pick_best_pdf(candidates)
            if ext in _PICK_LARGEST_EXTS:
                if ext in (".xml", ".xbrl") and len(candidates) > 1:
                    by_name = _pick_body_by_filename(candidates, rcept_no)
                    if by_name is not None:
                        return by_name
                return max(candidates, key=lambda i: i.file_size)
            return candidates[0]
    return None


def _parse_dart_xml_error(raw: bytes) -> tuple[str, str]:
    """
    DART XML 에러 응답 파싱.
    반환: (status_code, message)
    ZIP이 아닌 비XML 응답은 ValueError raise.
    """
    import xml.etree.ElementTree as ET

    if raw[:1] != b"<":
        raise ValueError(f"ZIP이 아닌 응답 수신 (첫 4바이트: {raw[:4].hex()})")

    try:
        root    = ET.fromstring(raw.decode("utf-8", errors="replace"))
        status  = (root.findtext("status")  or "").strip()
        message = (root.findtext("message") or "알 수 없는 오류").strip()
        return status, message
    except ET.ParseError:
        raise ValueError(f"비ZIP XML 파싱 실패 (첫 50바이트: {raw[:50]})")


def _mark_skipped(rcept_no: str, reason: str) -> None:
    """download_tasks 행을 skipped로 업데이트"""
    with get_session() as session:
        session.execute(
            update(DownloadTask)
            .where(DownloadTask.rcept_no == rcept_no)
            .values(status="skipped", last_error=reason)
        )


def _refresh_viewer_source(rcept_no: str) -> None:
    """2026-10-10 policy (docs/plans/viewer_xml_source_policy_2026-10-10.md): while the package
    has no main XML, layer 2 reads the printed document rebuilt from the web viewer. Build it on
    the first pending day, rebuild it when the document's statement sections change (that also
    flags a layer-2 reload). Never fails the download step."""
    try:
        from collector.legacy_downloader import LegacyDartScraper
        from collector.viewer_source import refresh_viewer, viewer_write_blocked
        blocked = viewer_write_blocked()
        if blocked:
            logger.warning(f"  ↳ 웹뷰 인쇄본 XML 생략({rcept_no}): {blocked}")
            return
        with get_session() as session:
            row = session.execute(
                select(Filing, Corporation)
                .join(Corporation, Filing.corp_code == Corporation.corp_code)
                .where(Filing.rcept_no == rcept_no)).one()
            near = _build_file_path(row.Corporation, row.Filing) / f"{rcept_no}.placeholder"
            scraper = LegacyDartScraper()
            try:
                result = refresh_viewer(session, scraper, rcept_no, str(near))
            finally:
                scraper.close()
        if result in ("built", "rebuilt"):
            logger.info(f"  ↳ 웹뷰 인쇄본 XML {result}: {rcept_no} (계층2 적재 대상)")
    except Exception as exc:  # noqa: BLE001 — the retry continues tomorrow
        logger.warning(f"  ↳ 웹뷰 인쇄본 XML 생성 실패(비치명, 다음 재시도에 다시): {rcept_no}: {exc}")


def _handle_xml_pending(rcept_no: str, api_err_msg: str) -> None:
    """[014](document.xml 아직 없음) 처리 — 2026-08-19 정책(모듈 상단 주석 참고).

    자동 폴백을 타지 않고 status='pending' 으로 되돌려 다음 데일리 실행이 document.xml
    을 다시 시도하게 한다. `attempts` 는 건드리지 않는다 — `run_downloads()`의
    `attempts < MAX_DOWNLOAD_ATTEMPTS`(=3) 게이트에 걸리면 최장 2개월 재시도가
    불가능해지므로, 이 게이트는 `xml_pending_since IS NOT NULL` 인 행에 한해
    별도로 우회한다(쿼리 쪽 처리, 이 함수는 관측 시각/알림만 담당).

    반환: 항상 None(=skipped) — `_download_one` 계약("True=completed, False=failed,
    None=skipped")과 맞춰 데일리 통계의 '실패' 카운트를 오염시키지 않는다.
    """
    now = datetime.utcnow()
    with get_session() as session:
        row = session.execute(
            select(DownloadTask.xml_pending_since, DownloadTask.xml_pending_last_alert_at)
            .where(DownloadTask.rcept_no == rcept_no)
        ).one()
        pending_since = row.xml_pending_since or now
        last_alert = row.xml_pending_last_alert_at

        days_pending = (now - pending_since).days
        should_alert = (
            days_pending >= XML_PENDING_ALERT_START_DAYS
            and (last_alert is None or (now - last_alert).days >= XML_PENDING_ALERT_INTERVAL_DAYS)
        )

        values = dict(status="pending", last_error=api_err_msg,
                      last_attempt_at=now, xml_pending_since=pending_since)
        if should_alert:
            values["xml_pending_last_alert_at"] = now

        session.execute(
            update(DownloadTask).where(DownloadTask.rcept_no == rcept_no).values(**values)
        )

    if should_alert:
        tag = ("🚨 XML_PENDING_ALERT(2개월+, 사람 판단 필요)" if days_pending >= XML_PENDING_ESCALATE_DAYS
               else "🔔 XML_PENDING_ALERT")
        logger.warning(
            f"  {tag} {rcept_no}: document.xml {days_pending}일째 미등록([014]) — "
            f"웹뷰 인쇄본으로 적재하며 {_VIEWER_RETRY_DAYS}일까지 재시도(logs/collect.err.log 검색용 태그)."
        )
    _refresh_viewer_source(rcept_no)
    return None


# ★2026-09-13 정책(사용자 결정, R96 후속 — 2026H1 반기보고서 5건 실측) — document.xml
# ZIP 자체는 정상 응답인데 그 안에 XML/XBRL이 아직 없고 PDF만 있는 경우(=회사가 사람이
# 읽는 서식을 먼저 내고 표준파일은 며칠~몇 주 뒤에 뒤늦게 올리는 관행, 위 [014] 정책과
# 같은 근본원인의 다른 얼굴). 실측: 2026-08-14 접수 반기보고서 5건이 접수 당시엔 PDF만
# 있었는데 한 달 뒤 재조회하니 XML이 올라와 있었다 — 그런데 그때는 "완료"로 이미 마감
# 처리돼 재조회 자체가 없었다. 이제는 이 경우도 [014]와 같은 정책으로 다룬다: 완료
# 처리하지 않고 PDF는 잠정 저장한 채 `status='pending'`+`xml_pending_since`로 남겨
# 데일리가 계속 document.xml을 재시도하게 한다 — 표준파일(XML/XBRL)이 실제로 올라오면
# 그때 `_mark_completed()`로 정식 완료(및 report_lines 재적재 대상 진입).
_XML_EXPECTED_REPORT_TYPES = frozenset({"annual", "half", "quarter"})


def _handle_standard_file_pending(
    rcept_no: str, dest_path: Path, file_type: str, file_size: int, api_note: str,
) -> None:
    """ZIP은 받았지만 표준파일(XML/XBRL)이 아직 없는 경우 — PDF 등은 잠정 저장하고
    `_handle_xml_pending()`과 같은 정책(무기한 재시도 + 30일부터 알림)으로 대기시킨다.

    `_handle_xml_pending()`과 달리 이미 받은 파일이 있으므로 `file_path`/`file_type`/
    `file_size`를 채워둔다 — 이 시점에 다른 소비자(PDF 복구 경로 등)가 참고할 수 있게.
    단 `status`는 `completed`가 아니라 `pending`이라 report_lines 재적재 유니버스
    (`dt.status='completed'` 필터)엔 안 걸린다 — 표준파일이 와서 진짜 완료돼야 들어간다.
    """
    now = datetime.utcnow()
    with get_session() as session:
        row = session.execute(
            select(DownloadTask.xml_pending_since, DownloadTask.xml_pending_last_alert_at)
            .where(DownloadTask.rcept_no == rcept_no)
        ).one()
        pending_since = row.xml_pending_since or now
        last_alert = row.xml_pending_last_alert_at

        days_pending = (now - pending_since).days
        should_alert = (
            days_pending >= XML_PENDING_ALERT_START_DAYS
            and (last_alert is None or (now - last_alert).days >= XML_PENDING_ALERT_INTERVAL_DAYS)
        )

        values = dict(status="pending", file_path=str(dest_path), file_type=file_type,
                      file_size=file_size, last_error=api_note,
                      last_attempt_at=now, xml_pending_since=pending_since)
        if should_alert:
            values["xml_pending_last_alert_at"] = now

        session.execute(
            update(DownloadTask).where(DownloadTask.rcept_no == rcept_no).values(**values)
        )

    if should_alert:
        tag = ("🚨 XML_PENDING_ALERT(2개월+, 사람 판단 필요)" if days_pending >= XML_PENDING_ESCALATE_DAYS
               else "🔔 XML_PENDING_ALERT")
        logger.warning(
            f"  {tag} {rcept_no}: 표준파일(XML/XBRL) {days_pending}일째 미등록"
            f"(현재 {file_type} 로 잠정 저장) — 웹뷰 인쇄본으로 적재하며 {_VIEWER_RETRY_DAYS}일까지 재시도."
        )
    _refresh_viewer_source(rcept_no)


def _build_file_path(
    corp: Corporation,
    filing: Filing,
) -> Path:
    """
    저장 경로 생성.
    raw_report/{market}/{corp_code}_{safe_name}/{report_type}/{fiscal_year}/{rcept_no}.{ext}
    → ext는 저장 시점에 결정되므로 여기서는 디렉토리까지만 반환.
    """
    market = corp.market or "UNKNOWN"
    folder_name = f"{corp.corp_code}_{corp.safe_name()}"
    # The company folder may exist on the NAS under its NFD spelling, which an NFC lookup no longer
    # finds after macOS 27.2.1 (collector/raw_paths.py): use the existing folder instead of creating a
    # second one, so the path stored in download_tasks is the one that opens on every volume.
    from collector.raw_paths import on_disk
    dest_dir = on_disk(
        RAW_REPORT_DIR
        / market
        / folder_name
        / filing.report_type
        / str(filing.fiscal_year or "unknown")
    )
    dest_dir.mkdir(parents=True, exist_ok=True)
    # Resolve again: for a company's very first file the folder did not exist above, so its name was still NFC while the
    # NAS stores NFD. That one path stopped opening minutes later and the filing was never loaded (2026-12-26, two corps).
    return on_disk(dest_dir)


def _try_xbrl_instance_fallback(
    scraper: "LegacyDartScraper",
    task: DownloadTask,
    filing: Filing,
    corp: Corporation,
) -> Optional[bool]:
    """
    OpenDART 014 오류 시, 웹 뷰어(PDF/HTML) 폴백보다 **먼저** 표준 XBRL 원문(ifrs.do) 시도.
    docs/plans/xbrl_instance_parser_2026-08-05.md — 정형 데이터라 PDF 텍스트 파싱보다 우선.

    ★2026-08-19부터 `_download_one()`은 014 시 이 함수를 자동으로 부르지 않는다(모듈 상단
    정책 주석 참고, `_handle_xml_pending()` 이 대신 처리) — 이 함수는 이제 **수동 호출
    전용**이다(예: 2개월 넘긴 필링을 사람이 판단해 직접 폴백시킬 때). 함수 자체는 그대로
    남겨둔다.

    실패(파라미터 추출 실패/XBRL 부재)해도 예외를 던지지 않고 None만 반환 —
    호출부가 그대로 기존 `_try_legacy_fallback()`으로 이어지게 한다(회귀 없음).
    반환: True=completed, None=여기서는 못 받음(호출부가 다음 폴백 시도)
    """
    logger.info(f"  ↷ API 014 → XBRL 원문(ifrs.do) 시도...")
    try:
        zip_bytes, dcm_no = scraper.fetch_xbrl_zip(task.rcept_no)
    except Exception as e:
        logger.debug(f"  XBRL fetch 오류: {e}")
        return None

    if not zip_bytes:
        return None

    dest_dir  = _build_file_path(corp, filing)
    dest_path = dest_dir / f"{task.rcept_no}.zip"
    tmp_path  = TMP_DIR / f"{task.rcept_no}.zip"

    tmp_path.write_bytes(zip_bytes)
    shutil.move(str(tmp_path), dest_path)

    file_size = dest_path.stat().st_size
    logger.success(
        f"  ✓ 저장 완료 [XBRL 원문]: {dest_path.relative_to(RAW_REPORT_DIR)} "
        f"({file_size / 1024:.0f} KB)"
    )
    _mark_completed(
        task.rcept_no, dest_path, "xbrl_zip", file_size,
        parser_track="XBRL_INSTANCE", dcm_no=dcm_no,
    )
    return True


def _try_legacy_fallback(
    scraper: "LegacyDartScraper",
    task: DownloadTask,
    filing: Filing,
    corp: Corporation,
    api_err_msg: str,
) -> Optional[bool]:
    """
    OpenDART 014 오류 시 DART 웹에서 직접 수집 시도.
    순서: PDF 우선 → HTML 뷰어 폴백

    ★2026-08-19부터 `_download_one()`은 014 시 이 함수를 자동으로 부르지 않는다
    (`_try_xbrl_instance_fallback()` 독스트링과 동일한 정책 — 수동 호출 전용).

    반환: True=completed, None=skipped
    """
    logger.info(f"  ↷ API 014 → 레거시 폴백 시도 (PDF 우선)...")
    content, fmt = scraper.fetch(task.rcept_no)

    if content:
        ext       = f".{fmt}"
        dest_dir  = _build_file_path(corp, filing)
        dest_path = dest_dir / f"{task.rcept_no}{ext}"
        tmp_path  = TMP_DIR / f"{task.rcept_no}{ext}"

        tmp_path.write_bytes(content)
        shutil.move(str(tmp_path), dest_path)

        file_size = dest_path.stat().st_size
        fmt_label = "legacy PDF" if fmt == "pdf" else "legacy HTML"
        logger.success(
            f"  ✓ 저장 완료 [{fmt_label}]: {dest_path.relative_to(RAW_REPORT_DIR)} "
            f"({file_size / 1024:.0f} KB)"
        )
        _mark_completed(task.rcept_no, dest_path, fmt, file_size)
        return True

    # PDF + HTML 모두 실패 → skipped
    reason = f"{api_err_msg} + 레거시 폴백 실패"
    logger.warning(f"  ↷ 레거시 폴백 실패 → skipped: {reason}")
    _mark_skipped(task.rcept_no, reason)
    return None


def _reset_stale_downloading(session) -> int:
    """
    'downloading' 상태로 멈춰있는 건(이전 크래시) → 'pending' 리셋.
    반환: 리셋 건 수
    """
    result = session.execute(
        update(DownloadTask)
        .where(DownloadTask.status == "downloading")
        .values(status="pending", last_error="이전 실행 크래시로 인한 리셋")
    )
    return result.rowcount


# ── 메인 다운로드 함수 ────────────────────────────────────────────────

def run_downloads(
    limit: Optional[int] = None,
    only_corp_codes: Optional[list[str]] = None,
) -> dict:
    """
    pending/failed(시도횟수 < MAX) download_tasks를 순서대로 처리.

    Args:
        limit:           처리할 최대 건 수 (None이면 전부)
        only_corp_codes: 지정 기업만 처리

    반환: {total_queued, completed, failed, skipped}
    """
    from collector.legacy_downloader import LegacyDartScraper

    client  = DartClient()
    scraper = LegacyDartScraper()
    run = CollectionRun(run_type="download", started_at=datetime.utcnow())
    stats = {"total_queued": 0, "completed": 0, "failed": 0, "skipped": 0}

    try:
        with get_session() as session:
            reset_count = _reset_stale_downloading(session)
            if reset_count:
                logger.warning(f"{reset_count}건의 stale 'downloading' 상태를 리셋했습니다.")

        # ── 처리 대상 쿼리 ───────────────────────────────────
        with get_session() as session:
            q = (
                select(DownloadTask)
                .join(Filing, DownloadTask.rcept_no == Filing.rcept_no)
                .join(Corporation, Filing.corp_code == Corporation.corp_code)
                .where(
                    DownloadTask.status.in_(["pending", "failed"]),
                    or_(
                        DownloadTask.attempts == None,
                        DownloadTask.attempts < MAX_DOWNLOAD_ATTEMPTS,
                        # ★2026-08-19: [014] 대기 중인 행은 attempts 상한과 무관하게 계속
                        # 재시도한다(최장 2개월, 모듈 상단 정책 주석) — 안 그러면 3일만에
                        # attempts=3 으로 막혀 매일 재시도가 끊긴다.
                        DownloadTask.xml_pending_since.isnot(None),
                    ),
                    # 2026-10-10: pending for document.xml longer than 180 days -> the viewer
                    # source is final, no more retries
                    or_(DownloadTask.xml_pending_since.is_(None),
                        DownloadTask.xml_pending_since
                        > datetime.utcnow() - timedelta(days=_VIEWER_RETRY_DAYS)),
                )
                .order_by(
                    Filing.corp_code.asc(),
                    Filing.fiscal_year.desc(),
                    DownloadTask.rcept_no.asc(),
                )
            )
            if only_corp_codes:
                q = q.where(Filing.corp_code.in_(only_corp_codes))
            if limit:
                q = q.limit(limit)

            tasks = session.scalars(q).all()

        stats["total_queued"] = len(tasks)
        logger.info(f"다운로드 대기 건수: {len(tasks):,}건")

        for idx, task in enumerate(tasks, 1):
            # 매 건마다 최신 DB 상태로 filing/corp 정보 로드
            with get_session() as session:
                filing = session.get(Filing, task.rcept_no)
                corp   = session.get(Corporation, filing.corp_code)

            logger.info(
                f"[{idx:>5}/{len(tasks)}] {corp.corp_name} "
                f"{filing.fiscal_year}{filing.fiscal_period} "
                f"{filing.report_type} ({task.rcept_no})"
            )

            try:
                result = _download_one(client, task, filing, corp, scraper)
            except DailyQuotaReached:
                logger.warning(
                    f"  → 중단 시점: 성공 {stats['completed']:,} / "
                    f"실패 {stats['failed']:,} / 스킵 {stats['skipped']:,}"
                )
                break
            if result is True:
                stats["completed"] += 1
            elif result is None:
                stats["skipped"] += 1
            else:
                stats["failed"] += 1

        # 실행 이력
        with get_session() as session:
            run.ended_at  = datetime.utcnow()
            run.total     = stats["total_queued"]
            run.completed = stats["completed"]
            run.failed    = stats["failed"]
            run.skipped   = stats["skipped"]
            run.api_calls = stats["completed"] + stats["failed"] + stats["skipped"]
            session.add(run)

        logger.success(
            f"다운로드 완료 — "
            f"성공 {stats['completed']:,} / 실패 {stats['failed']:,} / "
            f"스킵 {stats['skipped']:,} / 전체 {stats['total_queued']:,}건"
        )
        return stats

    finally:
        client.close()
        scraper.close()


def _download_one(
    client: DartClient,
    task: DownloadTask,
    filing: Filing,
    corp: Corporation,
    scraper: "LegacyDartScraper",
) -> Optional[bool]:
    """
    단일 공시 문서 다운로드 처리.

    흐름:
      1. OpenDART document.xml API → ZIP 다운로드
      2. 014(파일없음) 오류 시 → LegacyDartScraper 폴백 (dart.fss.or.kr 웹 뷰어)
      3. 020(API 사용량 소진) → 즉시 종료 / 013(문서 없음) → skipped
      4. 일시적 서버 오류 → failed (재시도 가능)

    반환: True=completed, False=failed, None=skipped
    """
    # ── 상태 → downloading ───────────────────────────────────
    with get_session() as session:
        session.execute(
            update(DownloadTask)
            .where(DownloadTask.rcept_no == task.rcept_no)
            .values(
                status="downloading",
                attempts=func.coalesce(DownloadTask.attempts, 0) + 1,
                last_attempt_at=datetime.utcnow(),
            )
        )

    try:
        # ── ZIP 다운로드 ─────────────────────────────────────
        zip_bytes = client.get_document_zip(task.rcept_no)

        # DART는 오류 시 XML 에러 메시지를 반환 (ZIP 매직 바이트로 구분)
        if zip_bytes[:2] != b"PK":
            status_code, message = _parse_dart_xml_error(zip_bytes)
            err_msg = f"DART 오류 [{status_code}]: {message}"

            if status_code == "014":
                # ── 014: document.xml 아직 없음 → 2026-08-19 정책(모듈 상단 주석): 자동
                # 폴백 없이 pending 유지 + 매일 재시도(최장 2개월, 30일부터 로그 알림) ──
                return _handle_xml_pending(task.rcept_no, err_msg)

            elif status_code == "020":
                # ── 020: API 일일 사용량 소진 → 즉시 종료 ────────
                logger.error(f"  ✋ DART API 사용량 소진(020) — 다운로드 중단: {message}")
                raise DartApiQuotaError(message)

            elif status_code == "013":
                # ── 013: 문서 자체가 없음 → skipped ──────────────
                logger.warning(f"  ↷ 문서 없음 → skipped: {err_msg}")
                _mark_skipped(task.rcept_no, err_msg)
                return None

            else:
                # ── 그 외 오류: 일시적 서버 문제 가능 → failed ───
                raise ValueError(err_msg)

        # ── ZIP 파싱 → 파일 선택 및 저장 ─────────────────────
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            best = _pick_best_file_by_size(zf, task.rcept_no)
            if best is None:
                # 인식 가능한 형식 없음 — 재시도 무의미하므로 skipped 처리
                all_exts = [Path(i.filename).suffix for i in zf.infolist()]
                logger.warning(f"  ↷ 처리 불가 형식 → skipped: {all_exts}")
                with get_session() as session:
                    session.execute(
                        update(DownloadTask)
                        .where(DownloadTask.rcept_no == task.rcept_no)
                        .values(
                            status="skipped",
                            last_error=f"미지원 파일 형식: {all_exts}",
                        )
                    )
                return None  # skipped

            # ── HWP/HTML 전용 ZIP: 파싱 불가 → 레거시 PDF 폴백 우선 ──
            # ZIP에 xml/pdf가 없고 hwp/html만 있으면(구형 공시), 웹뷰어에서
            # PDF를 먼저 시도한다. 실패 시 원본(hwp/html)을 그대로 보존.
            best_ext = Path(best.filename).suffix.lower()
            has_parseable = any(
                Path(i.filename).suffix.lower() in (".xml", ".xbrl", ".pdf")
                for i in zf.infolist()
            )
            if not has_parseable and best_ext in (".hwp", ".html", ".htm", ".zip"):
                logger.info(f"  ↷ 파싱 불가 형식({best_ext}) → 레거시 PDF 폴백 시도")
                try:
                    content, fmt = scraper.fetch(task.rcept_no)
                except Exception as e:
                    content, fmt = None, None
                    logger.debug(f"  레거시 fetch 오류: {e}")
                if content and fmt == "pdf":
                    dest_dir  = _build_file_path(corp, filing)
                    dest_path = dest_dir / f"{task.rcept_no}.pdf"
                    tmp_path  = TMP_DIR / f"{task.rcept_no}.pdf"
                    tmp_path.write_bytes(content)
                    shutil.move(str(tmp_path), dest_path)
                    fsize = dest_path.stat().st_size
                    logger.success(
                        f"  ✓ 저장 완료 [legacy PDF]: "
                        f"{dest_path.relative_to(RAW_REPORT_DIR)} ({fsize / 1024:.0f} KB)"
                    )
                    _mark_completed(task.rcept_no, dest_path, "pdf", fsize)
                    return True
                logger.info(f"  ↷ 레거시 PDF 폴백 실패 → 원본 형식({best_ext}) 보존")

            ext = Path(best.filename).suffix.lower() or ".bin"
            fmt_note = " [iXBRL]" if ext == ".xml" else ""
            dest_dir  = _build_file_path(corp, filing)
            dest_path = dest_dir / f"{task.rcept_no}{ext}"

            # 이미 완전히 다운로드된 파일이면 스킵
            if dest_path.exists() and dest_path.stat().st_size == best.file_size:
                logger.debug(f"  이미 존재 (동일 크기) → 스킵: {dest_path.name}")
                if ext != ".xml" and filing.report_type in _XML_EXPECTED_REPORT_TYPES:  # 2026-10-10: XBRL alone waits too
                    logger.info(f"  ⏳ 표준파일 미등록(현재 {ext})→ 대기 상태 유지: {task.rcept_no}")
                    _handle_standard_file_pending(
                        task.rcept_no, dest_path, ext.lstrip("."), best.file_size,
                        f"표준파일(XML/XBRL) 미등록 — {ext} 로 잠정 저장(동일크기 재확인)")
                    return None
                _mark_completed(task.rcept_no, dest_path, ext, best.file_size)
                return True

            # 압축 해제 → 저장 (primary)
            tmp_path = TMP_DIR / f"{task.rcept_no}{ext}"
            with zf.open(best) as src, open(tmp_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            shutil.move(str(tmp_path), dest_path)

            # ── PDF: 나머지 PDF 파일도 모두 저장 (병렬 재무제표 탐색용) ──
            # DART 구형 보고서는 재무제표가 별첨 PDF로 분리된 경우 있음
            # 형식: {rcept_no}_p2.pdf, {rcept_no}_p3.pdf …
            if ext == ".pdf":
                other_pdfs = [
                    i for i in zf.infolist()
                    if i.filename.lower().endswith(".pdf") and i != best
                ]
                for n, extra_info in enumerate(other_pdfs, 2):
                    extra_path = dest_dir / f"{task.rcept_no}_p{n}.pdf"
                    if extra_path.exists():
                        continue
                    tmp_extra = TMP_DIR / f"{task.rcept_no}_p{n}.pdf"
                    with zf.open(extra_info) as src, open(tmp_extra, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    shutil.move(str(tmp_extra), extra_path)
                if other_pdfs:
                    logger.debug(
                        f"  + 별첨 PDF {len(other_pdfs)}개 추가 저장 "
                        f"(_p2~_p{len(other_pdfs)+1})"
                    )

        file_size = dest_path.stat().st_size
        logger.success(
            f"  ✓ 저장 완료{fmt_note}: {dest_path.relative_to(RAW_REPORT_DIR)} "
            f"({file_size / 1024 / 1024:.1f} MB)"
        )
        if ext != ".xml" and filing.report_type in _XML_EXPECTED_REPORT_TYPES:  # 2026-10-10: XBRL alone waits too
            # R103(2026-09-13) — 표준파일(XML/XBRL) 대신 PDF 등만 있는 최근 정기보고서.
            # 완료 처리하지 않고 대기시켜 데일리가 document.xml 을 계속 재시도하게 한다
            # (모듈 상단 [014] 정책과 같은 근본원인 — 표준파일이 뒤늦게 올라오는 관행).
            logger.info(
                f"  ⏳ 표준파일(XML/XBRL) 미등록(현재 {ext.lstrip('.')}) — "
                f"완료 처리 보류, 데일리 재시도 대상으로 남김: {task.rcept_no}")
            _handle_standard_file_pending(
                task.rcept_no, dest_path, ext.lstrip("."), file_size,
                f"표준파일(XML/XBRL) 미등록 — {ext.lstrip('.')} 로 잠정 저장")
            return None
        _mark_completed(task.rcept_no, dest_path, ext.lstrip("."), file_size)

        # 다운로드 완료 후 짧은 대기 (서버 부하 경감)
        if MIN_DOWNLOAD_INTERVAL > 0:
            import time
            time.sleep(MIN_DOWNLOAD_INTERVAL)

        return True

    except DailyQuotaReached:
        # API 사용량 소진(서버 020) 또는 클라이언트 일일 한도 도달 —
        # 상위 루프(run_downloads)로 전파해 즉시 종료 (task를 failed로 기록하지 않음)
        raise
    except Exception as e:
        err_msg = str(e)[:500]
        logger.warning(f"  ✗ 다운로드 실패: {err_msg}")
        with get_session() as session:
            session.execute(
                update(DownloadTask)
                .where(DownloadTask.rcept_no == task.rcept_no)
                .values(status="failed", last_error=err_msg)
            )
        return False


def _mark_completed(
    rcept_no: str,
    dest_path: Path,
    file_type: str,
    file_size: int,
    parser_track: Optional[str] = None,
    dcm_no: Optional[str] = None,
) -> None:
    """다운로드 성공 시 DB 업데이트.

    parser_track/dcm_no는 XBRL 원문 폴백(_try_xbrl_instance_fallback) 전용 —
    기존 호출부는 넘기지 않으므로 해당 컬럼은 그대로 NULL 유지(회귀 없음).
    """
    values = dict(
        status="completed",
        file_path=str(dest_path),
        file_type=file_type.lstrip("."),
        file_size=file_size,
        completed_at=datetime.utcnow(),
        # 한동안 [014] 대기(xml_pending_since 설정)했다가 이번에 마침내 성공한 행이면
        # 정리 — 남아있으면 이후 조회에서 "여전히 대기 중"으로 착시를 준다.
        xml_pending_since=None,
        xml_pending_last_alert_at=None,
    )
    if file_type.lstrip(".") == "xml":
        # 2026-10-10: the main XML arrived for a filing loaded from the viewer -> reload layer 2
        # from it (collector/note_lines_sync.py honours the flag even for loaded filings)
        with get_session() as session:
            had_viewer = session.execute(
                select(DownloadTask.viewer_xml_path).where(DownloadTask.rcept_no == rcept_no)
            ).scalar()
        if had_viewer:
            values["layer2_reload_pending"] = True
    if parser_track is not None:
        values["parser_track"] = parser_track
    if dcm_no is not None:
        values["dcm_no"] = dcm_no

    with get_session() as session:
        session.execute(
            update(DownloadTask)
            .where(DownloadTask.rcept_no == rcept_no)
            .values(**values)
        )
