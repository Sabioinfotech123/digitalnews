"""Read-only lexical retrieval engine for Company RAG legal documents.

Provides:
- Conservative legal query parsing and statutory term extraction.
- SQL wildcard escaping and parameter binding.
- Thread-safe single-concurrency execution lock to protect EC2 resources.
- PostgreSQL statement_timeout enforcement with clean connection recovery.
- In-memory bounded TTL cache for repeated queries.
- Explainable ranking based on statutory and procedural term match weights.
- Clean text excerpt extraction using metadata prefix normalization.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor

from app.core.config import Settings, get_settings
from app.core.rag_database import RAGDatabaseManager, rag_db_manager
from app.schemas.rag import RAGSearchResultItem

logger = logging.getLogger("aknews.rag_lexical")


class RetrievalTimeoutError(Exception):
    """Raised when a database retrieval query exceeds the statement timeout."""


class LexicalRetrievalError(Exception):
    """Raised when lexical retrieval execution fails."""


# ------------------------------------------------------------------------------
# 1. Legal Query Parser
# ------------------------------------------------------------------------------

# Minimum safe SQL execution budget threshold (250 milliseconds)
MIN_RETRIEVAL_BUDGET_MS: int = 250
MIN_RETRIEVAL_BUDGET_SECONDS: float = 0.25

# Stopwords to discard from legal query tokenization
LEGAL_STOPWORDS: Set[str] = {
    "a", "about", "act", "all", "an", "and", "any", "are", "as", "at",
    "be", "been", "by", "can", "case", "cases", "court", "did", "do",
    "does", "explain", "file", "filed", "find", "for", "from", "get",
    "give", "has", "have", "he", "her", "high", "his", "honble", "how",
    "i", "in", "is", "it", "its", "judgment", "judgments", "law", "matter",
    "matters", "me", "my", "no", "not", "of", "on", "or", "order", "orders",
    "procedure", "procedures", "process", "processes", "rule", "rules",
    "our", "petition", "petitions", "petitioner", "provide", "regarding",
    "related", "respondent", "search", "section", "sections", "she", "show",
    "state", "tell", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "to", "under", "versus", "vs", "v", "was",
    "we", "were", "what", "when", "where", "which", "who", "will", "with",
    "would", "you", "your", "telangana", "hyderabad", "andhra", "pradesh",
    "challenged", "provision",
    # Conversational question words and inquiry meta-terms (never mandatory in court chunks)
    "essential", "essentials", "ground", "grounds", "significance", "significant",
    "principle", "principles", "element", "elements", "scope", "meaning", "definition",
    "overview", "summary", "concept", "concepts", "applicable", "application", "governing",
    "condition", "conditions", "factor", "factors", "requirement", "requirements",
    "relevance", "relevant", "detail", "details", "aspect", "aspects", "proceeding", "proceedings",
}

# Known statutory enactment years (should not be treated as mandatory chunk text filters)
KNOWN_ENACTMENT_YEARS: Set[str] = {
    "1860", "1872", "1881", "1894", "1908", "1973", "1988", "1996", "2000", "2005", "2019", "2023",
}

# Known statutory act abbreviations and legal doctrines
KNOWN_ACTS: Dict[str, str] = {
    "ipc": "IPC",
    "indian penal code": "IPC",
    "crpc": "CrPC",
    "cr.p.c.": "CrPC",
    "cr.p.c": "CrPC",
    "code of criminal procedure": "CrPC",
    "criminal procedure code": "CrPC",
    "cpc": "CPC",
    "c.p.c.": "CPC",
    "c.p.c": "CPC",
    "code of civil procedure": "CPC",
    "civil procedure code": "CPC",
    "ni act": "Negotiable Instruments Act",
    "negotiable instruments act": "Negotiable Instruments Act",
    "negotiable instruments": "Negotiable Instruments Act",
    "land acquisition act": "Land Acquisition Act",
    "land acquisition": "Land Acquisition Act",
    "motor vehicles act": "Motor Vehicles Act",
    "mv act": "Motor Vehicles Act",
    "motor accident": "Motor Accident",
    "macma": "MACMA",
    "ghmc act": "GHMC Act",
    "ghmc": "GHMC Act",
    "dharani": "Dharani",
    "pattadar passbook": "Pattadar Passbook",
    "pattadar passbooks": "Pattadar Passbook",
    "pattadar": "Pattadar",
    "passbook": "Passbook",
    "passbooks": "Passbook",
    "contempt of court": "Contempt of Court",
    "contempt of courts act": "Contempt of Court",
    "contempt": "Contempt of Court",
    "domestic violence act": "Domestic Violence Act",
    "dv act": "Domestic Violence Act",
    "bnss": "BNSS",
    "bharatiya nagarik suraksha sanhita": "BNSS",
}

# Known legal remedies and procedural terms
KNOWN_REMEDIES: Dict[str, str] = {
    "quashing": "quashing",
    "quash": "quashing",
    "quashed": "quashing",
    "regular bail": "regular bail",
    "anticipatory bail": "anticipatory bail",
    "bail": "bail",
    "demolition": "demolition",
    "demolition notice": "demolition notice",
    "demolition notices": "demolition notice",
    "compensation": "compensation",
    "award": "compensation",
    "enhancement": "compensation",
    "mutation": "mutation",
    "dishonour": "dishonour of cheque",
    "dishonoured": "dishonour of cheque",
    "insufficient funds": "insufficient funds",
    "cheque bounce": "cheque bounce",
    "cheque": "cheque",
    "cheques": "cheque",
    "compassionate appointment": "compassionate appointment",
    "compassionate": "compassionate appointment",
    "disciplinary": "disciplinary proceedings",
    "disciplinary proceedings": "disciplinary proceedings",
    "disciplinary matters": "disciplinary proceedings",
    "charge memo": "charge memo",
    "removal from service": "removal from service",
    "dismissal from service": "dismissal from service",
    "wilful disobedience": "wilful disobedience",
    "criminal proceedings": "criminal proceedings",
}

# Court case type canonicalization mapping
CASE_TYPE_MAP: Dict[str, Tuple[str, str]] = {
    "criminal petition": ("CRIMINAL PETITION", "CRLP"),
    "crl.p": ("CRIMINAL PETITION", "CRLP"),
    "crlp": ("CRIMINAL PETITION", "CRLP"),
    "crl p": ("CRIMINAL PETITION", "CRLP"),
    "writ petition": ("WRIT PETITION", "WP"),
    "w.p": ("WRIT PETITION", "WP"),
    "wp": ("WRIT PETITION", "WP"),
    "w p": ("WRIT PETITION", "WP"),
    "civil revision petition": ("CIVIL REVISION PETITION", "CRP"),
    "c.r.p": ("CIVIL REVISION PETITION", "CRP"),
    "crp": ("CIVIL REVISION PETITION", "CRP"),
    "c r p": ("CIVIL REVISION PETITION", "CRP"),
    "writ appeal": ("WRIT APPEAL", "WA"),
    "w.a": ("WRIT APPEAL", "WA"),
    "wa": ("WRIT APPEAL", "WA"),
    "w a": ("WRIT APPEAL", "WA"),
    "criminal appeal": ("CRIMINAL APPEAL", "CRLA"),
    "crl.a": ("CRIMINAL APPEAL", "CRLA"),
    "crla": ("CRIMINAL APPEAL", "CRLA"),
    "crl a": ("CRIMINAL APPEAL", "CRLA"),
    "city civil court appeal": ("CITY CIVIL COURT APPEAL", "CCCA"),
    "ccca": ("CITY CIVIL COURT APPEAL", "CCCA"),
    "contempt case": ("CONTEMPT CASE", "CC"),
    "cc": ("CONTEMPT CASE", "CC"),
    "c c": ("CONTEMPT CASE", "CC"),
}

# Months normalization mappings for aggregate legal queries
MONTHS_MAP: Dict[str, int] = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

MONTH_NAMES: Dict[int, str] = {
    1: "January", 2: "February", 3: "March", 4: "April",
    5: "May", 6: "June", 7: "July", 8: "August",
    9: "September", 10: "October", 11: "November", 12: "December",
}

# Strongly identifying ingestion metadata keys
INGESTION_METADATA_KEYS: Set[str] = {
    "_raw_storage_reference",
    "_source_pk",
    "_source_schema",
    "_source_table",
    "_source_url",
    "bench_judge",
    "source",
}

# Regex recognizing serialized ingestion metadata headers in chunk_text
INGESTION_PREFIX_RE = re.compile(
    r'^\s*\{\s*"(?:_raw_storage_reference|_source_pk)"[\s\S]*?'
    r'(?:'
        r'"_source_schema"\s*:?\s*"?\s*'
        r'|'
        r'"_source_url"\s*:\s*"https?://[^\n"]*'
        r'|'
        r'"bench_judge"\s*:\s*"[^"\n]*(?:",\s*"|)'
    r')'
    r'[\s\S]*?'
    r'(?:\r?\n\r?\n|\n)',
    re.MULTILINE,
)


class LegalTextSanitizer:
    """Safe, deterministic sanitizer that removes leading ingestion metadata prefixes."""

    _json_decoder = json.JSONDecoder()

    @classmethod
    def sanitize(cls, text: Optional[str]) -> str:
        """Strip ingestion JSON prefixes without altering valid judgment text."""
        if not text:
            return ""

        stripped = text.strip()
        if not stripped.startswith("{"):
            return text

        # Quick check: do ingestion keys appear in the opening block?
        prefix_sample = text[:500]
        has_ingestion_marker = any(k in prefix_sample for k in INGESTION_METADATA_KEYS)

        # 1. Preferred approach: parse JSON object at the start using raw_decode
        try:
            leading_space_len = len(text) - len(text.lstrip())
            obj, end_idx = cls._json_decoder.raw_decode(text[leading_space_len:])
            total_end = leading_space_len + end_idx
            if isinstance(obj, dict):
                # Verify that the decoded object actually contains ingestion keys
                if any(k in obj for k in INGESTION_METADATA_KEYS):
                    # Cleanly extract legal text following the JSON object
                    rest = text[total_end:]
                    cleaned = re.sub(r'^(?:tshc|tsh)?\s*"?,?\s*', '', rest)
                    return cleaned.lstrip('\r\n')
                else:
                    # Valid JSON object not containing ingestion metadata (e.g. legal JSON)
                    return text
        except (json.JSONDecodeError, ValueError):
            pass

        # 2. Fallback boundary search for malformed/unclosed JSON prefixes
        if has_ingestion_marker:
            idx = text.find("\n\n")
            if idx != -1 and idx < 800:
                cleaned = text[idx + 2:]
                cleaned = re.sub(r'^(?:tshc|tsh)?\s*"?,?\s*', '', cleaned)
                return cleaned.lstrip('\r\n')

            # Also check single newline if within 500 chars
            idx_single = text.find("\n")
            if idx_single != -1 and idx_single < 500:
                cleaned = text[idx_single + 1:]
                cleaned = re.sub(r'^(?:tshc|tsh)?\s*"?,?\s*', '', cleaned)
                return cleaned.lstrip('\r\n')

            # 3. Unsafe chunk: chunk contains ingestion keys but cannot be safely separated
            # Return empty string to prevent exposing raw Windows paths or internal metadata
            logger.warning("Unsafe ingestion chunk detected with unseparable metadata; suppressing content.")
            return ""

        return text


class ParsedLegalQuery:
    """Structured representation of an analyzed legal query."""

    def __init__(
        self,
        raw_query: str,
        statutory_sections: List[str],
        act_names: List[str],
        remedies: List[str],
        keywords: List[str],
        search_patterns: List[str],
        case_numbers: Optional[List[str]] = None,
        case_types: Optional[List[str]] = None,
        case_years: Optional[List[str]] = None,
        parties: Optional[List[str]] = None,
        courts: Optional[List[str]] = None,
        canonical_case_ids: Optional[List[str]] = None,
        is_aggregate_query: bool = False,
        target_month: Optional[int] = None,
        target_month_name: Optional[str] = None,
        target_year: Optional[int] = None,
        aggregate_intent: Optional[str] = None,
    ) -> None:
        self.raw_query = raw_query
        self.statutory_sections = statutory_sections
        self.act_names = act_names
        self.remedies = remedies
        self.keywords = keywords
        self.search_patterns = search_patterns
        self.case_numbers = case_numbers or []
        self.case_types = case_types or []
        self.case_years = case_years or []
        self.parties = parties or []
        self.courts = courts or []
        self.canonical_case_ids = canonical_case_ids or []
        self.is_aggregate_query = is_aggregate_query
        self.target_month = target_month
        self.target_month_name = target_month_name
        self.target_year = target_year
        self.aggregate_intent = aggregate_intent

    @property
    def has_case_identifier(self) -> bool:
        """Indicates whether this query contains a structured case identifier."""
        return bool(self.case_numbers and (self.case_years or self.case_types or self.parties))

    @property
    def all_target_terms(self) -> List[str]:
        """Return combined unique high-signal terms for explainability."""
        seen: Set[str] = set()
        res: List[str] = []
        for sec in self.statutory_sections:
            term = f"Section {sec}"
            if term.lower() not in seen:
                seen.add(term.lower())
                res.append(term)
        for term in (
            self.canonical_case_ids
            + self.parties
            + self.act_names
            + self.remedies
            + self.keywords
        ):
            term_clean = term.strip()
            if term_clean and term_clean.lower() not in seen:
                seen.add(term_clean.lower())
                res.append(term_clean)
        return res


class LegalQueryParser:
    """Extracts statutory sections, act names, case numbers, parties, and keywords."""

    @classmethod
    def normalize_case_type(cls, val: Optional[str]) -> Optional[str]:
        """Normalize case type abbreviation or full description to canonical uppercase name.

        Examples:
            'CRLP', 'Crl.P.', 'crlp', 'Criminal Petition' -> 'CRIMINAL PETITION'
            'WP', 'W.P.', 'wp', 'Writ Petition'           -> 'WRIT PETITION'
            'CRP', 'C.R.P.', 'crp', 'Civil Revision'       -> 'CIVIL REVISION PETITION'
            'WA', 'W.A.', 'wa', 'Writ Appeal'             -> 'WRIT APPEAL'
            'CRLA', 'Crl.A.', 'Criminal Appeal'           -> 'CRIMINAL APPEAL'
            'CCCA', 'City Civil Court Appeal'             -> 'CITY CIVIL COURT APPEAL'
            'CC', 'Contempt Case'                         -> 'CONTEMPT CASE'
        """
        if not val or not isinstance(val, str):
            return None
        cleaned = re.sub(r'[\.\s_-]+', ' ', val.strip().lower())
        if cleaned in CASE_TYPE_MAP:
            return CASE_TYPE_MAP[cleaned][0]
        raw_clean = val.strip().lower()
        if raw_clean in CASE_TYPE_MAP:
            return CASE_TYPE_MAP[raw_clean][0]
        for k, (canonical_name, _) in sorted(CASE_TYPE_MAP.items(), key=lambda x: len(x[0]), reverse=True):
            if re.search(r'\b' + re.escape(k) + r'\b', cleaned):
                return canonical_name
        return None

    @classmethod
    def extract_case_type_from_case_number(cls, case_num: Optional[str]) -> Optional[str]:
        """Extract and normalize canonical case type from a case number prefix if present."""
        if not case_num or not isinstance(case_num, str):
            return None
        m = re.match(r'^\s*([A-Za-z\.\s_-]+?)(?:\s*(?:no\.?|nos\.?)?\s*\d|\s*/\s*\d)', case_num, re.IGNORECASE)
        if m:
            prefix = m.group(1).strip()
            return cls.normalize_case_type(prefix)
        return None

    @staticmethod
    def escape_ilike(s: str) -> str:
        """Escape SQL LIKE/ILIKE wildcard characters (% and _) and backslashes."""
        return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    @classmethod
    def parse(cls, query: str, max_patterns: int = 4, max_length: int = 500) -> ParsedLegalQuery:
        """Parse user query into high-signal legal terms, structured case components, and search patterns."""
        if not query or not query.strip():
            raise ValueError("Query string cannot be empty.")

        clean_query = query.strip()[:max_length]
        lower_query = clean_query.lower()

        statutory_sections: List[str] = []
        act_names: List[str] = []
        remedies: List[str] = []
        keywords: List[str] = []
        case_numbers: List[str] = []
        case_types: List[str] = []
        case_years: List[str] = []
        parties: List[str] = []
        courts: List[str] = []
        canonical_case_ids: List[str] = []

        # -------------------------------------------------------------
        # 0. Check for Aggregation / Case Count / Case List Intent
        # -------------------------------------------------------------
        is_aggregate_query = False
        target_month = None
        target_month_name = None
        target_year = None
        aggregate_intent = None

        count_pattern = re.compile(
            r'\b(?:'
            r'how\s+many\s+(?:cases?|judgments?|orders?|petitions?|appeals?|decisions?)'
            r'|'
            r'count\s+(?:of\s+|for\s+|in\s+)?(?:cases?|judgments?|orders?|petitions?|appeals?|decisions?)'
            r'|'
            r'number\s+of\s+(?:cases?|judgments?|orders?|petitions?|appeals?|decisions?)'
            r'|'
            r'total\s+(?:number\s+of\s+)?(?:cases?|judgments?|orders?|petitions?|appeals?|decisions?)'
            r'|'
            r'cases?\s+(?:decided|filed|disposed|listed)\s+(?:in|during)'
            r')\b',
            re.IGNORECASE,
        )

        list_pattern = re.compile(
            r'\b(?:'
            r'(?:list|show|display|provide|give)\s+(?:me\s+)?(?:the\s+|all\s+)?(?:a\s+list\s+of\s+)?(?:cases?|judgments?|orders?|petitions?|appeals?|decisions?)'
            r'|'
            r'(?:cases?|judgments?|orders?|petitions?|appeals?|decisions?)\s+(?:in|from|for|of)\s+[a-zA-Z]+\s+list\b'
            r'|'
            r'(?:cases?|judgments?|orders?|petitions?|appeals?|decisions?)\s+list\b'
            r')\b',
            re.IGNORECASE,
        )

        # Check for month
        for m_str, m_num in sorted(MONTHS_MAP.items(), key=lambda x: len(x[0]), reverse=True):
            if re.search(r'\b' + re.escape(m_str) + r'(?:\s+month)?\b', lower_query):
                target_month = m_num
                target_month_name = MONTH_NAMES[m_num]
                break

        # Check for year (4-digit year, typically 1900-2099)
        year_match = re.search(r'\b(19\d\d|20[0-2]\d)\b', clean_query)
        if year_match:
            target_year = int(year_match.group(1))

        # Distinct intent determination (list takes priority over generic count patterns)
        if target_month:
            if list_pattern.search(clean_query):
                is_aggregate_query = True
                aggregate_intent = "case_list"
            elif count_pattern.search(clean_query):
                is_aggregate_query = True
                aggregate_intent = "case_count"

        # -------------------------------------------------------------
        # 1. Extract Court Case Numbers, Types, and Years
        # -------------------------------------------------------------
        # Full type + number + year: e.g. "Criminal Petition No. 2785 of 2024", "Crl.P. No. 2785/2024"
        case_pattern_full = re.compile(
            r'\b(criminal\s+petition|crl\.?\s*p\.?|crlp|writ\s+petition|w\.?\s*p\.?|wp|civil\s+revision\s+petition|c\.?\s*r\.?\s*p\.?|crp|writ\s+appeal|w\.?\s*a\.?|wa|criminal\s+appeal|crl\.?\s*a\.?|crla)\s*(?:no\.?|nos\.?)?\s*(\d{1,6})\s*(?:of|/|-)\s*(\d{4})\b',
            re.IGNORECASE,
        )
        for match in case_pattern_full.finditer(clean_query):
            raw_type, num, yr = match.groups()
            clean_type = re.sub(r'[\.\s]+', ' ', raw_type.lower()).strip()
            clean_type_compact = re.sub(r'[\.\s]+', '', raw_type.lower()).strip()
            lookup = clean_type if clean_type in CASE_TYPE_MAP else clean_type_compact
            full_type, shorthand = CASE_TYPE_MAP.get(lookup, (raw_type.upper(), raw_type.upper()))
            if num not in case_numbers:
                case_numbers.append(num)
            if yr not in case_years:
                case_years.append(yr)
            if full_type not in case_types:
                case_types.append(full_type)
            canonical = f"{shorthand} {num}/{yr}"
            if canonical not in canonical_case_ids:
                canonical_case_ids.append(canonical)

        # Shorthand: e.g. "CRLP 2785/2024" or "WP 21285/2026"
        case_pattern_short = re.compile(r'\b([a-zA-Z]{2,6})\s*(\d{1,6})\s*/\s*(\d{4})\b', re.IGNORECASE)
        for match in case_pattern_short.finditer(clean_query):
            raw_type, num, yr = match.groups()
            clean_type = raw_type.lower()
            if clean_type in CASE_TYPE_MAP:
                full_type, shorthand = CASE_TYPE_MAP[clean_type]
                if num not in case_numbers:
                    case_numbers.append(num)
                if yr not in case_years:
                    case_years.append(yr)
                if full_type not in case_types:
                    case_types.append(full_type)
                canonical = f"{shorthand} {num}/{yr}"
                if canonical not in canonical_case_ids:
                    canonical_case_ids.append(canonical)

        # Standalone: "Petition No. 2785 of 2024"
        case_pattern_petition = re.compile(r'\b(?:petition|appeal)\s*(?:no\.?|nos\.?)?\s*(\d{1,6})\s*(?:of|/|-)\s*(\d{4})\b', re.IGNORECASE)
        for match in case_pattern_petition.finditer(clean_query):
            num, yr = match.groups()
            if num not in case_numbers:
                case_numbers.append(num)
            if yr not in case_years:
                case_years.append(yr)
            canonical = f"{num}/{yr}"
            if canonical not in canonical_case_ids:
                canonical_case_ids.append(canonical)

        # -------------------------------------------------------------
        # 2. Extract Party Names
        # -------------------------------------------------------------
        # e.g. "In G. Balraj vs The State of Telangana"
        party_vs_m = re.search(
            r'\b(?:in\s+)?([A-Z][A-Za-z0-9\.\s_]{2,30}?)\s+(?:vs\.?|v\.?|versus)\s+([A-Z][A-Za-z0-9\.\s_]{2,40}?)(?:,|\bjudgment\b|\border\b|\bdate\b|\bon\b|\bcriminal\b|\bwrit\b|$)',
            clean_query,
            re.IGNORECASE,
        )
        if party_vs_m:
            p1, p2 = party_vs_m.groups()
            p1_clean = p1.strip()
            p2_clean = p2.strip()
            if p1_clean and p1_clean.lower() not in ("what", "which", "where", "in"):
                parties.append(p1_clean)
            if p2_clean and p2_clean.lower() not in ("what", "which", "where", "in"):
                parties.append(p2_clean)
        else:
            # Check for party name preceding case type (e.g. "G. Balraj Criminal Petition 2785 of 2024")
            party_pre_m = re.search(
                r'\b([A-Z]\.?\s*[A-Z][a-zA-Z]+)\s+(?:criminal|writ|civil|crlp|wp|crp|wa)\b',
                clean_query,
                re.IGNORECASE,
            )
            if party_pre_m:
                parties.append(party_pre_m.group(1).strip())

        # -------------------------------------------------------------
        # 3. Extract Courts and Jurisdictions
        # -------------------------------------------------------------
        if "telangana" in lower_query:
            courts.append("Telangana")
        if "high court" in lower_query:
            courts.append("High Court")
        if "supreme court" in lower_query:
            courts.append("Supreme Court")

        # -------------------------------------------------------------
        # 4. Extract Explicit Statutory Sections (Strict Rules)
        # -------------------------------------------------------------
        # Explicit section indicators: Section 138, Sec 482, Sec. 439, s. 138, u/s 498A
        section_pattern = re.compile(
            r"\b(?:sections?|secs?\.?|s\.|u/s)\s*(\d+[a-zA-Z]?(?:-\w+)?(?:\(\d+\))?)(?:\s*(?:and|,|/|&)\s*(\d+[a-zA-Z]?))*\b",
            re.IGNORECASE,
        )
        for match in section_pattern.finditer(clean_query):
            for group_idx in range(1, (match.lastindex or 1) + 1):
                val = match.group(group_idx)
                if val:
                    sec_num = val.replace("-", "").upper()
                    # CRITICAL RULE: NEVER allow petition numbers or 4-digit years to become sections!
                    if sec_num not in case_numbers and sec_num not in case_years:
                        if sec_num not in statutory_sections:
                            statutory_sections.append(sec_num)

        # Fallback for bare section numbers: ONLY if alpha-suffixed (e.g. 498A, 138A)
        # or followed directly by act abbreviation (e.g. "302 IPC", "482 CrPC")
        bare_sec_act_pattern = re.compile(r"\b(\d+[a-zA-Z]?)\s*(?:ipc|crpc|cpc|ni\s+act)\b", re.IGNORECASE)
        for match in bare_sec_act_pattern.finditer(clean_query):
            sec = match.group(1).upper()
            if sec not in case_numbers and sec not in case_years:
                if sec not in statutory_sections:
                    statutory_sections.append(sec)

        bare_alpha_pattern = re.compile(r"\b(\d{2,4}[a-zA-Z])\b")
        for match in bare_alpha_pattern.finditer(clean_query):
            sec = match.group(1).upper()
            if sec not in case_numbers and sec not in case_years:
                if sec not in statutory_sections:
                    statutory_sections.append(sec)

        # -------------------------------------------------------------
        # 5. Extract Known Acts and Remedies
        # -------------------------------------------------------------
        for act_phrase, act_canonical in sorted(KNOWN_ACTS.items(), key=lambda x: len(x[0]), reverse=True):
            if re.search(r"\b" + re.escape(act_phrase) + r"\b", lower_query):
                if act_canonical not in act_names:
                    act_names.append(act_canonical)

        for rem_phrase, rem_canonical in sorted(KNOWN_REMEDIES.items(), key=lambda x: len(x[0]), reverse=True):
            if re.search(r"\b" + re.escape(rem_phrase) + r"\b", lower_query):
                if rem_canonical not in remedies:
                    remedies.append(rem_canonical)

        # -------------------------------------------------------------
        # 6. Extract High-Signal Keywords (Excluding Stopwords & Extracted)
        # -------------------------------------------------------------
        words = re.findall(r"\b[A-Za-z0-9_-]{3,}\b", clean_query)
        extracted_lowers = (
            {s.lower() for s in statutory_sections}
            | {a.lower() for a in act_names}
            | {r.lower() for r in remedies}
            | {p.lower() for p in parties}
            | {c.lower() for c in courts}
            | {cn.lower() for cn in case_numbers}
            | {cy.lower() for cy in case_years}
        )
        for w in words:
            w_lower = w.lower()
            if w in KNOWN_ENACTMENT_YEARS or w_lower in KNOWN_ENACTMENT_YEARS:
                continue
            if (
                w_lower not in LEGAL_STOPWORDS
                and w_lower not in extracted_lowers
                and not any(w_lower in el for el in extracted_lowers)
            ):
                if w not in keywords:
                    keywords.append(w)

        # -------------------------------------------------------------
        # 7. Construct SQL ILIKE Search Patterns (Phase 1 Candidate Retrieval)
        # -------------------------------------------------------------
        # Keep SQL candidate filters focused on core legal anchors (max 3 patterns).
        # Avoid over-constraining the sequential scan with trailing conversational keywords.
        search_terms: List[str] = []
        for sec in statutory_sections:
            if sec not in search_terms:
                search_terms.append(sec)

        for act in act_names:
            term = "Negotiable Instruments" if "Negotiable" in act else act
            if term not in search_terms:
                search_terms.append(term)

        for rem in remedies:
            root = "quash" if "quash" in rem else rem.split()[0]
            if root not in search_terms and len(search_terms) < 3:
                search_terms.append(root)

        # Include specific party tokens in search terms if available
        for p in parties:
            p_tokens = [t for t in re.findall(r'[A-Za-z]{3,}', p) if t.lower() not in LEGAL_STOPWORDS]
            for pt in p_tokens:
                if pt not in search_terms and len(search_terms) < 3:
                    search_terms.append(pt)

        # Only promote keywords to mandatory SQL search patterns if we lack strong statutory anchors
        if not (statutory_sections and act_names):
            for kw in keywords:
                if kw not in search_terms and len(search_terms) < 3:
                    search_terms.append(kw)

        search_patterns = [
            f"%{cls.escape_ilike(t)}%" for t in search_terms[:3]
        ]

        # Fallback if no patterns could be extracted and non-stopword words exist
        if not search_patterns and words:
            cand = [w for w in words if w.lower() not in LEGAL_STOPWORDS]
            if cand:
                longest = max(cand, key=len)
                search_patterns = [f"%{cls.escape_ilike(longest)}%"]
                keywords.append(longest)

        return ParsedLegalQuery(
            raw_query=clean_query,
            statutory_sections=statutory_sections,
            act_names=act_names,
            remedies=remedies,
            keywords=keywords,
            search_patterns=search_patterns,
            case_numbers=case_numbers,
            case_types=case_types,
            case_years=case_years,
            parties=parties,
            courts=courts,
            canonical_case_ids=canonical_case_ids,
            is_aggregate_query=is_aggregate_query,
            target_month=target_month,
            target_month_name=target_month_name,
            target_year=target_year,
            aggregate_intent=aggregate_intent,
        )

    @classmethod
    def generate_case_candidates(cls, parsed: ParsedLegalQuery) -> List[str]:
        """Generate normalized candidate case number representations for exact B-tree matching.

        Preserves original numbers, years, and specific case types while strictly preventing
        cross-type contamination (e.g. WP numbers will never generate CRLP prefixes).
        """
        candidates: List[str] = []

        def add_cand(c: str) -> None:
            c_clean = c.strip()
            if c_clean and c_clean not in candidates:
                candidates.append(c_clean)

        # 1. Existing canonical IDs
        for cid in parsed.canonical_case_ids:
            add_cand(cid)

        # 2. Case type-specific candidates
        TYPE_PREFIX_VARIANTS: Dict[str, Tuple[List[str], str]] = {
            "CRIMINAL PETITION": (["CRLP", "Crl.P.", "Crl.P", "Criminal Petition", "CRIMINAL PETITION"], "CRLP"),
            "WRIT PETITION": (["WP", "W.P.", "W.P", "Writ Petition", "WRIT PETITION"], "WP"),
            "CIVIL REVISION PETITION": (["CRP", "C.R.P.", "C.R.P", "Civil Revision Petition", "CIVIL REVISION PETITION"], "CRP"),
            "WRIT APPEAL": (["WA", "W.A.", "W.A", "Writ Appeal", "WRIT APPEAL"], "WA"),
            "CRIMINAL APPEAL": (["CRLA", "Crl.A.", "Crl.A", "Criminal Appeal", "CRIMINAL APPEAL"], "CRLA"),
            "CITY CIVIL COURT APPEAL": (["CCCA", "City Civil Court Appeal", "CITY CIVIL COURT APPEAL"], "CCCA"),
            "CONTEMPT CASE": (["CC", "Contempt Case", "CONTEMPT CASE"], "CC"),
        }

        for num in parsed.case_numbers:
            for yr in (parsed.case_years or [""]):
                years = [yr]
                if len(yr) == 4 and yr.isdigit():
                    years.append(yr[-2:])

                if parsed.case_types:
                    for ct in parsed.case_types:
                        ct_upper = ct.upper()
                        variants, shorthand = TYPE_PREFIX_VARIANTS.get(ct_upper, ([ct, ct_upper], ct))
                        if ct_upper not in variants:
                            variants = list(variants) + [ct_upper]
                        for pfx in variants:
                            for y in years:
                                if y:
                                    add_cand(f"{pfx} {num}/{y}")
                                    add_cand(f"{pfx}/{num}/{y}")
                                    add_cand(f"{pfx} {num} of {y}")
                                    add_cand(f"{pfx} {num} OF {y}")
                                    add_cand(f"{pfx} No. {num} of {y}")
                                    add_cand(f"{pfx} No.{num} of {y}")
                                    add_cand(f"{pfx} NO. {num} OF {y}")
                                else:
                                    add_cand(f"{pfx} {num}")
                                    add_cand(f"{pfx}/{num}")
                                    add_cand(f"{pfx} No. {num}")
                else:
                    for y in years:
                        if y:
                            add_cand(f"{num}/{y}")
                            add_cand(f"{num} of {y}")
                            add_cand(f"{num} OF {y}")
                        else:
                            add_cand(num)

                # Unprefixed number/year fallback
                for y in years:
                    if y:
                        add_cand(f"{num}/{y}")
                        add_cand(f"{num} of {y}")
                        add_cand(f"{num} OF {y}")
            if not parsed.case_years:
                add_cand(num)

        return candidates


# ------------------------------------------------------------------------------
# 2. In-Memory Bounded TTL Cache
# ------------------------------------------------------------------------------

class LexicalSearchCache:
    """Thread-safe, bounded in-memory LRU/TTL cache for lexical search queries.

    Never persists query contents to disk. Entries expire after ttl_seconds.
    """

    def __init__(self, max_size: int = 100, ttl_seconds: int = 300) -> None:
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self._cache: Dict[str, Tuple[float, List[RAGSearchResultItem], float]] = {}
        self._lock = threading.Lock()

    def _make_key(self, query: str, top_k: int) -> str:
        return f"{query.strip().lower()}:{top_k}"

    def get(self, query: str, top_k: int) -> Optional[Tuple[List[RAGSearchResultItem], float]]:
        """Return cached results and retrieval_time_ms if unexpired, else None."""
        key = self._make_key(query, top_k)
        now = time.time()
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            ts, results, retrieval_time_ms = entry
            if now - ts > self.ttl_seconds:
                del self._cache[key]
                return None
            return copy.deepcopy(results), retrieval_time_ms

    def set(
        self,
        query: str,
        top_k: int,
        results: List[RAGSearchResultItem],
        retrieval_time_ms: float,
    ) -> None:
        """Store search results with current timestamp, evicting oldest if capacity exceeded."""
        if not results:
            return
        key = self._make_key(query, top_k)
        now = time.time()
        with self._lock:
            if len(self._cache) >= self.max_size and key not in self._cache:
                # Evict oldest entry
                oldest_key = min(self._cache.keys(), key=lambda k: self._cache[k][0])
                del self._cache[oldest_key]
            self._cache[key] = (now, copy.deepcopy(results), retrieval_time_ms)

    def clear(self) -> None:
        """Clear all cached entries."""
        with self._lock:
            self._cache.clear()


# Global singleton cache instance
_lexical_cache = LexicalSearchCache(max_size=100, ttl_seconds=300)


# ------------------------------------------------------------------------------
# 3. Lexical Retrieval Service
# ------------------------------------------------------------------------------

class LexicalRetrievalService:
    """Thread-safe, read-only legal document retrieval service using bounded ILIKE queries."""

    # Concurrency control: strictly 1 lexical scan running at any time per application process.
    # NOTE: This threading.Semaphore is process-local. In multi-worker deployments (e.g. Uvicorn with
    # --workers N), up to N concurrent scans could execute simultaneously across separate processes.
    # To strictly enforce global concurrency across workers, use a single-worker Uvicorn configuration
    # or distributed Redis lock.
    _concurrency_lock = threading.Semaphore(1)

    def __init__(
        self,
        db: Optional[RAGDatabaseManager] = None,
        cache: Optional[LexicalSearchCache] = None,
        settings: Optional[Settings] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.db = db or rag_db_manager
        self.cache = cache if cache is not None else _lexical_cache
        self.parser = LegalQueryParser()

    @staticmethod
    def _extract_title(payload: Optional[Dict[str, Any]], sr_row: Dict[str, Any]) -> Optional[str]:
        """Extract title or headline from payload or identifiers."""
        if isinstance(payload, dict):
            for candidate in ("title", "headline", "case_title", "case_name", "article_title", "name"):
                val = payload.get(candidate)
                if val is not None and str(val).strip():
                    return str(val).strip()

        case_id = sr_row.get("case_id")
        if case_id is not None and str(case_id).strip():
            return f"Case: {case_id}"
        doc_id = sr_row.get("document_id")
        if doc_id is not None and str(doc_id).strip():
            return f"Document: {doc_id}"
        return None

    @staticmethod
    def _extract_date(payload: Optional[Dict[str, Any]]) -> Optional[str]:
        """Extract verified judgment date from source payload.

        Prioritizes verified judgment date keys. Explicitly rejects filing_date
        and ingestion timestamps (created_at, ingested_at) to avoid date misattribution.
        """
        if isinstance(payload, dict):
            for candidate in (
                "order_judgment_date",
                "judgment_date",
                "decision_date",
                "date",
                "publication_date",
            ):
                val = payload.get(candidate)
                if val is not None and str(val).strip():
                    return str(val).strip()
        return None

    @staticmethod
    def normalize_chunk_text(raw_chunk_text: str) -> str:
        """Strip unclosed JSON metadata prefix from stored chunk text."""
        return LegalTextSanitizer.sanitize(raw_chunk_text)

    def _score_and_rank_candidate(
        self,
        row: Dict[str, Any],
        parsed: ParsedLegalQuery,
    ) -> Tuple[float, str, List[str], str]:
        """Score candidate chunk deterministically based on statutory, procedural, and party matches.

        Returns:
            Tuple of:
                - numeric explainable score (higher = stronger match)
                - match_type classification
                - list of matched terms
                - clean text excerpt
        """
        raw_text = str(row.get("chunk_text") or "")
        clean_text = self.normalize_chunk_text(raw_text)
        lower_text = clean_text.lower()

        matched_terms: List[str] = []
        score = 0.0

        # 1. Statutory Section Match (+4.0 per section)
        for sec in parsed.statutory_sections:
            if re.search(r"\b" + re.escape(sec.lower()) + r"\b", lower_text):
                matched_terms.append(f"Section {sec}")
                score += 4.0

        # 2. Statutory Act Match (+3.0 per act)
        for act in parsed.act_names:
            act_pat = act.lower()
            if act_pat == "ipc" and ("ipc" in lower_text or "indian penal code" in lower_text):
                matched_terms.append("IPC")
                score += 3.0
            elif act_pat == "crpc" and ("crpc" in lower_text or "cr.p.c" in lower_text or "criminal procedure" in lower_text):
                matched_terms.append("CrPC")
                score += 3.0
            elif act_pat == "negotiable instruments act" and ("negotiable instruments" in lower_text or "section 138" in lower_text):
                matched_terms.append("Negotiable Instruments Act")
                score += 3.0
            elif act_pat in lower_text:
                matched_terms.append(act)
                score += 3.0

        # 3. Legal Remedy / Procedure Match (+3.0 per remedy)
        for rem in parsed.remedies:
            rem_pat = rem.lower()
            if rem_pat in lower_text:
                matched_terms.append(rem)
                score += 3.0
            elif rem_pat == "quashing" and ("quash" in lower_text or "quashed" in lower_text):
                matched_terms.append("quashing")
                score += 3.0
            elif rem_pat == "regular bail" and ("bail" in lower_text or "439" in lower_text):
                matched_terms.append("regular bail")
                score += 2.5

        # 4. Party and Canonical Case ID Matches (+3.5 per match)
        for party in parsed.parties:
            for p_tok in re.findall(r'[A-Za-z]{3,}', party):
                if p_tok.lower() not in LEGAL_STOPWORDS and p_tok.lower() in lower_text:
                    if not any(p_tok.lower() in m.lower() for m in matched_terms):
                        matched_terms.append(p_tok)
                        score += 3.5

        for cid in parsed.canonical_case_ids:
            if cid.lower() in lower_text and cid not in matched_terms:
                matched_terms.append(cid)
                score += 4.0

        # 5. Keyword Match (+1.5 per keyword)
        for kw in parsed.keywords:
            kw_pat = kw.lower()
            if kw_pat in lower_text and not any(kw_pat in m.lower() for m in matched_terms):
                matched_terms.append(kw)
                score += 1.5

        # 6. Density bonus: if 3 or more distinct target terms appear in the same chunk
        if len(matched_terms) >= 3:
            score += 2.0
        elif len(matched_terms) >= 2:
            score += 1.0

        # Determine match classification
        has_sec = any("Section" in t for t in matched_terms)
        has_act = any(t in ("IPC", "CrPC", "CPC", "Negotiable Instruments Act", "Land Acquisition Act", "GHMC Act", "BNSS") for t in matched_terms)
        has_rem = any(t in KNOWN_REMEDIES.values() for t in matched_terms)
        has_case = any(cid in matched_terms for cid in parsed.canonical_case_ids) or any(
            any(p_tok.lower() in t.lower() for p_tok in re.findall(r'[A-Za-z]{3,}', p))
            for p in parsed.parties
            for t in matched_terms
        )

        if has_case:
            match_type = "case_identifier_match"
        elif has_sec and (has_act or has_rem):
            match_type = "statutory_phrase"
        elif has_sec or has_act:
            match_type = "statutory_reference"
        elif has_rem:
            match_type = "legal_procedure"
        else:
            match_type = "keyword_match"

        # Generate readable excerpt (first 350 chars of clean document text)
        clean_excerpt = clean_text[:350].strip()
        if len(clean_text) > 350:
            clean_excerpt += "..."

        return round(score, 2), match_type, matched_terms, clean_excerpt

    @classmethod
    def _resolve_record_case_type(cls, rec: Dict[str, Any], payload: Dict[str, Any]) -> Optional[str]:
        """Determine positively established canonical case type from record payload or case_number prefix.

        Returns canonical case type (e.g. 'CRIMINAL PETITION', 'WRIT PETITION') or None if ambiguous/missing.
        """
        ct_field = payload.get("case_type") or rec.get("case_type")
        ct_norm = LegalQueryParser.normalize_case_type(ct_field)

        case_num = payload.get("case_number") or rec.get("case_id")
        pfx_norm = LegalQueryParser.extract_case_type_from_case_number(case_num)

        # If both are present and conflict, cannot positively establish
        if ct_norm and pfx_norm and ct_norm != pfx_norm:
            return None
        return ct_norm or pfx_norm

    @staticmethod
    def _matches_party(parsed_parties: List[str], pet_str: str, resp_str: str) -> bool:
        """Check if any substantive token from parsed parties genuinely matches petitioner or respondent.

        Requires word-boundary match on distinct, non-generic tokens (>= 3 chars, not stopwords or titles).
        """
        if not parsed_parties or (not pet_str and not resp_str):
            return False

        target_combined = f" {pet_str.lower()} {resp_str.lower()} "
        for p in parsed_parties:
            cleaned = re.sub(
                r'\b(?:mrs?|dr|sri|smt|shri|advocate|counsel|m/s|state of|union of)\b',
                '',
                p,
                flags=re.IGNORECASE,
            )
            tokens = [
                t.lower()
                for t in re.findall(r'[A-Za-z]{3,}', cleaned)
                if t.lower() not in LEGAL_STOPWORDS
            ]
            for t in tokens:
                if re.search(r'\b' + re.escape(t) + r'\b', target_combined):
                    return True
        return False

    def search_case_by_metadata(
        self,
        parsed: ParsedLegalQuery,
        top_k: int = 5,
    ) -> Tuple[List[RAGSearchResultItem], float, float]:
        """Perform metadata-first case retrieval using structured case_number, case_type, and parties.

        Strictly enforces case-type isolation and the minimum execution budget guard (250ms).
        """
        # Build normalized candidate representations of the case number
        case_candidates = self.parser.generate_case_candidates(parsed)
        if not case_candidates:
            return [], 0.0, 0.0

        party_filter: Optional[str] = None
        if parsed.parties:
            for p in parsed.parties:
                words = [w for w in re.findall(r'[A-Za-z]{3,}', p) if w.lower() not in LEGAL_STOPWORDS]
                if words:
                    party_filter = f"%{words[-1]}%"
                    break

        timeout_seconds = getattr(self.settings, "rag_lexical_timeout_seconds", 4.0)
        t0_start = time.perf_counter()

        def get_remaining_timeout_s() -> float:
            elapsed = time.perf_counter() - t0_start
            return timeout_seconds - elapsed

        # 1. Budget guard before semaphore acquisition
        rem_s = get_remaining_timeout_s()
        if rem_s < MIN_RETRIEVAL_BUDGET_SECONDS:
            logger.warning(
                "Retrieval budget exhausted before acquiring lock: %.2fs remaining (< %.2fs)",
                rem_s,
                MIN_RETRIEVAL_BUDGET_SECONDS,
            )
            raise RetrievalTimeoutError(
                f"Metadata search exceeded statement timeout of {timeout_seconds}s "
                f"(budget exhausted before lock acquisition: {int(rem_s * 1000)}ms remaining)."
            )

        if not self._concurrency_lock.acquire(timeout=rem_s):
            logger.warning("Metadata search rejected: concurrency limit exceeded.")
            raise RetrievalTimeoutError(
                "A lexical/metadata search is already in progress on the Company RAG database. Please retry shortly."
            )

        raw_records: List[Dict[str, Any]] = []
        retrieval_time_ms = 0.0
        try:
            t0_db = time.perf_counter()
            with self.db.get_connection() as conn:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    try:
                        # 2. Budget guard before metadata record query
                        rem_s = get_remaining_timeout_s()
                        if rem_s < MIN_RETRIEVAL_BUDGET_SECONDS:
                            logger.warning(
                                "Retrieval budget exhausted before metadata query: %dms remaining (< %dms)",
                                int(rem_s * 1000),
                                MIN_RETRIEVAL_BUDGET_MS,
                            )
                            raise RetrievalTimeoutError(
                                f"Metadata search exceeded statement timeout of {timeout_seconds}s "
                                f"(insufficient budget before record query: {int(rem_s * 1000)}ms remaining)."
                            )

                        timeout_ms = int(rem_s * 1000)
                        cur.execute(f"SET statement_timeout = {timeout_ms};")

                        # Strategy 1: Exact match on canonical case IDs if present
                        if parsed.canonical_case_ids:
                            cur.execute(
                                """
                                SELECT 
                                    sr.record_id, sr.source_schema, sr.source_table, sr.source_pk,
                                    sr.document_id, sr.case_id, sr.source_url, sr.source_payload
                                FROM rag.source_records sr
                                WHERE sr.source_payload->>'case_number' = ANY(%s)
                                ORDER BY sr.record_id ASC
                                LIMIT 5;
                                """,
                                [parsed.canonical_case_ids],
                            )
                            raw_records = [dict(r) for r in cur.fetchall()]

                        # Strategy 2: If no exact canonical match, search with all candidates and party filter
                        if not raw_records:
                            where_parts = ["sr.source_payload->>'case_number' = ANY(%s)"]
                            params: List[Any] = [case_candidates]
                            if party_filter:
                                where_parts.append(
                                    "(sr.source_payload->>'petitioner' ILIKE %s OR sr.source_payload->>'respondent' ILIKE %s)"
                                )
                                params.extend([party_filter, party_filter])
                            sql = f"""
                                SELECT 
                                    sr.record_id, sr.source_schema, sr.source_table, sr.source_pk,
                                    sr.document_id, sr.case_id, sr.source_url, sr.source_payload
                                FROM rag.source_records sr
                                WHERE {" AND ".join(where_parts)}
                                ORDER BY sr.record_id ASC
                                LIMIT 5;
                            """
                            cur.execute(sql, params)
                            raw_records = [dict(r) for r in cur.fetchall()]

                        if not raw_records:
                            retrieval_time_ms = round((time.perf_counter() - t0_db) * 1000, 2)
                            return [], 0.0, retrieval_time_ms

                        # 3. Strict Case-Type Isolation and Eligibility Filter
                        requested_case_types = {
                            LegalQueryParser.normalize_case_type(ct)
                            for ct in parsed.case_types
                            if LegalQueryParser.normalize_case_type(ct)
                        }

                        eligible_records: List[Dict[str, Any]] = []
                        for rec in raw_records:
                            payload = rec.get("source_payload") or {}
                            if isinstance(payload, str):
                                try:
                                    payload = json.loads(payload)
                                except Exception:
                                    payload = {}
                            rec_ct = self._resolve_record_case_type(rec, payload)
                            if requested_case_types:
                                # When user asked for a specific case type, candidate MUST positively match!
                                if not rec_ct or rec_ct not in requested_case_types:
                                    logger.info(
                                        "Excluding record %s: resolved case type '%s' does not match requested %s",
                                        rec.get("record_id"),
                                        rec_ct,
                                        requested_case_types,
                                    )
                                    continue
                            eligible_records.append(rec)

                        if not eligible_records:
                            logger.info("All retrieved records excluded due to case-type conflict or ambiguity.")
                            retrieval_time_ms = round((time.perf_counter() - t0_db) * 1000, 2)
                            return [], 0.0, retrieval_time_ms

                        # Re-rank strictly eligible candidates using validated scoring
                        def score_record(rec: Dict[str, Any]) -> float:
                            payload = rec.get("source_payload") or {}
                            if isinstance(payload, str):
                                try:
                                    payload = json.loads(payload)
                                except Exception:
                                    payload = {}
                            r_score = 0.0
                            r_case_no = str(payload.get("case_number") or rec.get("case_id") or "").strip().upper()
                            for cid in parsed.canonical_case_ids:
                                if r_case_no == cid.upper():
                                    r_score += 10.0
                                    break
                            rec_ct = self._resolve_record_case_type(rec, payload)
                            if requested_case_types and rec_ct in requested_case_types:
                                r_score += 10.0
                            pet = str(payload.get("petitioner") or "")
                            resp = str(payload.get("respondent") or "")
                            if self._matches_party(parsed.parties, pet, resp):
                                r_score += 5.0
                            return r_score

                        eligible_records.sort(key=lambda r: (score_record(r), -r.get("record_id", 0)), reverse=True)
                        matched_records = eligible_records[:2]
                        matched_record_ids = [r["record_id"] for r in matched_records]

                        # 4. Budget guard before targeted chunk fetch
                        rem_chunk_s = get_remaining_timeout_s()
                        if rem_chunk_s < MIN_RETRIEVAL_BUDGET_SECONDS:
                            logger.warning(
                                "Retrieval budget exhausted before chunk fetch: %dms remaining (< %dms)",
                                int(rem_chunk_s * 1000),
                                MIN_RETRIEVAL_BUDGET_MS,
                            )
                            raise RetrievalTimeoutError(
                                f"Metadata search exceeded statement timeout of {timeout_seconds}s "
                                f"(insufficient budget before chunk fetch: {int(rem_chunk_s * 1000)}ms remaining)."
                            )

                        cur.execute(f"SET statement_timeout = {int(rem_chunk_s * 1000)};")
                        cur.execute(
                            """
                            SELECT 
                                tc.chunk_id, tc.source_record_id, tc.chunk_text,
                                tc.page_number, tc.chunk_index, tc.metadata AS chunk_metadata
                            FROM rag.text_chunks tc
                            WHERE tc.source_record_id = ANY(%s)
                            ORDER BY tc.source_record_id ASC, tc.chunk_index ASC;
                            """,
                            [matched_record_ids],
                        )
                        raw_chunks = [dict(r) for r in cur.fetchall()]
                    except RetrievalTimeoutError:
                        raise
                    except Exception as query_exc:
                        exc_str = str(query_exc).lower()
                        if "canceling statement due to statement timeout" in exc_str or isinstance(
                            query_exc, psycopg2.errors.QueryCanceled
                        ):
                            logger.warning("Metadata case query timed out after %ss", timeout_seconds)
                            raise RetrievalTimeoutError(
                                f"Metadata search exceeded statement timeout of {timeout_seconds}s."
                            ) from query_exc
                        logger.error("Metadata case query error: %s", query_exc)
                        raise LexicalRetrievalError(f"Database query error: {query_exc}") from query_exc
                    finally:
                        try:
                            if hasattr(conn, "autocommit") and not conn.autocommit:
                                if getattr(conn, "status", None) == psycopg2.extensions.STATUS_IN_TRANSACTION:
                                    conn.rollback()
                            cur.execute("RESET statement_timeout;")
                        except Exception:
                            pass

            retrieval_time_ms = round((time.perf_counter() - t0_db) * 1000, 2)
        finally:
            self._concurrency_lock.release()

        # Build records map and rank chunks
        record_map = {r["record_id"]: r for r in raw_records}
        scored_items: List[RAGSearchResultItem] = []
        for c in raw_chunks:
            rec = record_map.get(c["source_record_id"], {})
            payload = rec.get("source_payload") or {}
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except Exception:
                    payload = {}

            clean_text = LegalTextSanitizer.sanitize(str(c.get("chunk_text") or ""))
            clean_excerpt = clean_text[:350].strip()
            if len(clean_text) > 350:
                clean_excerpt += "..."

            pet = payload.get("petitioner") or ""
            resp = payload.get("respondent") or ""
            case_no = payload.get("case_number") or f"Case {rec.get('case_id')}"
            title = f"{case_no}: {pet[:35]} vs {resp[:35]}" if pet and resp else case_no

            # Score chunk:
            chunk_lower = clean_text.lower()
            q_lower = parsed.raw_query.lower()
            score = 10.0
            # Chunk 0 bonus (heading, filing info, order challenged)
            if c.get("chunk_index") == 0:
                score += 3.0
            # Statutory match bonus
            for sec in parsed.statutory_sections:
                if sec.lower() in chunk_lower:
                    score += 4.0
            # Question relevance keywords (e.g. order, challenged, quash, petition)
            for kw in ("order", "challenged", "quash", "crl.m.p", "petition", "dismiss"):
                if kw in q_lower and kw in chunk_lower:
                    score += 2.0

            item = RAGSearchResultItem(
                chunk_id=int(c["chunk_id"]),
                source_record_id=int(c["source_record_id"]),
                chunk_text=clean_text,
                page_number=c.get("page_number"),
                chunk_index=c.get("chunk_index"),
                similarity_score=None,
                distance=None,
                lexical_score=round(score, 2),
                match_type="metadata_case_match",
                matched_terms=[case_no] + ([party_filter.replace("%", "")] if party_filter else []),
                clean_excerpt=clean_excerpt,
                document_id=str(rec.get("document_id") or ""),
                case_id=str(payload.get("case_number") or rec.get("case_id") or ""),
                source_schema=rec.get("source_schema"),
                source_table=rec.get("source_table"),
                source_url=rec.get("source_url"),
                title=title,
                date=payload.get("order_judgment_date") or self._extract_date(payload),
                metadata=c.get("chunk_metadata") if isinstance(c.get("chunk_metadata"), dict) else {},
            )
            scored_items.append(item)

        scored_items.sort(key=lambda x: (x.lexical_score or 0.0, -(x.chunk_index or 0)), reverse=True)
        for idx, item in enumerate(scored_items, start=1):
            item.rank = idx

        return scored_items[:top_k], 0.0, retrieval_time_ms

    def search_lexical_chunks(
        self,
        query: str,
        top_k: int = 5,
    ) -> Tuple[List[RAGSearchResultItem], float, float]:
        """Execute bounded, read-only lexical retrieval with timeout and concurrency safeguards.

        Args:
            query: User search query text (max 500 characters).
            top_k: Number of results to retrieve (1 to 5).

        Returns:
            Tuple of:
                - List of RAGSearchResultItem (with rank, lexical_score, matched_terms, clean_excerpt)
                - Embedding time (always 0.0 ms for lexical)
                - Database retrieval latency in milliseconds
        """
        if not query or not query.strip():
            raise ValueError("Query string cannot be empty.")

        # Bound query length
        max_q_len = getattr(self.settings, "rag_max_query_length", 500)
        clean_query = query.strip()[:max_q_len]

        # Bound top_k (capped at 5 for Stage 3B.1)
        max_results = getattr(self.settings, "rag_max_lexical_results", 5)
        top_k = max(1, min(max_results, top_k))

        # Check in-memory cache first
        cached = self.cache.get(clean_query, top_k)
        if cached is not None:
            results, db_time_ms = cached
            logger.debug("Lexical cache hit for query: '%s' (top_k=%s)", clean_query, top_k)
            return results, 0.0, db_time_ms

        t0_call = time.perf_counter()
        timeout_seconds = getattr(self.settings, "rag_lexical_timeout_seconds", 4.0)

        # Parse query into statutory and legal tokens
        parsed = self.parser.parse(clean_query)

        # Implementation 2: Try metadata-first case retrieval if structured case identifier is present
        if parsed.has_case_identifier:
            try:
                case_results, _, case_db_ms = self.search_case_by_metadata(parsed, top_k)
                if case_results:
                    logger.info(
                        "Metadata-first retrieval succeeded for '%s': retrieved %d chunks in %.2fms",
                        clean_query,
                        len(case_results),
                        case_db_ms,
                    )
                    self.cache.set(clean_query, top_k, case_results, case_db_ms)
                    return case_results, 0.0, case_db_ms

                # Controlled termination for case-specific queries: do NOT run expensive full-text scan
                logger.info(
                    "Metadata-first lookup yielded 0 rows for case query '%s'; avoiding expensive full-corpus fallback.",
                    clean_query,
                )
                return [], 0.0, case_db_ms
            except RetrievalTimeoutError:
                raise
            except Exception as meta_exc:
                logger.error("Metadata-first retrieval error: %s", meta_exc)
                raise LexicalRetrievalError(f"Database retrieval error: {meta_exc}") from meta_exc

        if not parsed.search_patterns:
            logger.info("No searchable legal patterns could be extracted for query: '%s'", clean_query)
            return [], 0.0, 0.0

        # Build parameterized SQL query
        where_clauses = ["tc.chunk_text ILIKE %s" for _ in parsed.search_patterns]
        where_sql = " AND ".join(where_clauses)

        # Retrieve up to top_k * 4 candidates (capped at 20) for in-memory re-ranking and diversity selection
        fetch_limit = min(20, top_k * 4)
        params: List[Any] = list(parsed.search_patterns) + [fetch_limit]

        sql = f"""
            SELECT
                tc.chunk_id,
                tc.source_record_id,
                tc.chunk_text,
                tc.page_number,
                tc.chunk_index,
                tc.metadata AS chunk_metadata,
                sr.source_schema,
                sr.source_table,
                sr.source_pk,
                sr.document_id,
                sr.case_id,
                sr.source_url,
                sr.source_payload
            FROM rag.text_chunks tc
            JOIN rag.source_records sr ON tc.source_record_id = sr.record_id
            WHERE {where_sql}
            LIMIT %s;
        """

        raw_rows: List[Dict[str, Any]] = []
        retrieval_time_ms = 0.0
        lock_wait_ms = 0.0
        conn_acquire_ms = 0.0
        sql_exec_ms = 0.0

        # Acquire concurrency lock to strictly serialize scans within this process
        t0_lock = time.perf_counter()
        rem_lock_s = timeout_seconds - (time.perf_counter() - t0_call)
        if rem_lock_s <= 0.0:
            raise RetrievalTimeoutError(
                f"Database lexical search exceeded statement timeout of {timeout_seconds}s "
                f"(budget exhausted before lock acquisition: 0ms remaining)."
            )

        if not self._concurrency_lock.acquire(timeout=max(0.001, rem_lock_s)):
            logger.warning("Lexical search rejected: concurrency limit exceeded.")
            raise RetrievalTimeoutError(
                "A lexical search is already in progress on the Company RAG database. Please retry shortly."
            )
        lock_wait_ms = round((time.perf_counter() - t0_lock) * 1000, 2)

        try:
            # Check minimum safe execution budget (250ms) after lock acquisition
            elapsed_after_lock = time.perf_counter() - t0_call
            rem_sql_s = timeout_seconds - elapsed_after_lock
            if rem_sql_s < MIN_RETRIEVAL_BUDGET_SECONDS:
                logger.warning(
                    "Time budget exhausted while waiting for concurrency lock: %.2fs remaining (< %.2fs)",
                    rem_sql_s,
                    MIN_RETRIEVAL_BUDGET_SECONDS,
                )
                raise RetrievalTimeoutError(
                    f"Database lexical search exceeded statement timeout of {timeout_seconds}s "
                    f"(insufficient budget after lock wait: {int(rem_sql_s * 1000)}ms < {MIN_RETRIEVAL_BUDGET_MS}ms)."
                )
            timeout_ms = int(rem_sql_s * 1000)

            t0_db = time.perf_counter()
            t0_conn = time.perf_counter()
            with self.db.get_connection() as conn:
                conn_acquire_ms = round((time.perf_counter() - t0_conn) * 1000, 2)
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    # Enforce strict statement timeout for this specific query
                    try:
                        cur.execute(f"SET statement_timeout = {timeout_ms};")
                        t0_sql = time.perf_counter()
                        cur.execute(sql, params)
                        raw_rows = [dict(r) for r in cur.fetchall()]
                        sql_exec_ms = round((time.perf_counter() - t0_sql) * 1000, 2)
                    except Exception as query_exc:
                        # Catch PostgreSQL timeout cancellation specifically
                        exc_str = str(query_exc).lower()
                        if "canceling statement due to statement timeout" in exc_str or isinstance(
                            query_exc, psycopg2.errors.QueryCanceled
                        ):
                            logger.warning(
                                "Lexical query timed out after %ss: '%s'",
                                timeout_seconds,
                                clean_query,
                            )
                            raise RetrievalTimeoutError(
                                f"Database lexical search exceeded statement timeout of {timeout_seconds}s."
                            ) from query_exc
                        logger.error("Lexical query execution error: %s", query_exc)
                        raise LexicalRetrievalError(f"Database query error: {query_exc}") from query_exc
                    finally:
                        # ALWAYS reset statement_timeout before releasing connection back to pool
                        try:
                            if hasattr(conn, "autocommit") and not conn.autocommit:
                                if getattr(conn, "status", None) == psycopg2.extensions.STATUS_IN_TRANSACTION:
                                    conn.rollback()
                            cur.execute("RESET statement_timeout;")
                        except Exception as reset_err:
                            logger.warning("Failed to reset statement_timeout on connection: %s", reset_err)
                            try:
                                conn.rollback()
                            except Exception:
                                pass

            retrieval_time_ms = round((time.perf_counter() - t0_db) * 1000, 2)
        finally:
            self._concurrency_lock.release()

        # Score and re-rank candidates in memory
        t0_post = time.perf_counter()
        scored_candidates = []
        for row in raw_rows:
            score, match_type, matched_terms, clean_excerpt = self._score_and_rank_candidate(row, parsed)
            # Filter out weak matches: must have at least 1 verified matched term and score >= 1.5
            if score >= 1.5 and matched_terms:
                scored_candidates.append({
                    "row": row,
                    "score": score,
                    "match_type": match_type,
                    "matched_terms": matched_terms,
                    "clean_excerpt": clean_excerpt,
                })

        # Deterministic secondary tiebreaker: sort by score DESC, then chunk_id ASC
        scored_candidates.sort(key=lambda x: (x["score"], -x["row"]["chunk_id"]), reverse=True)
        post_process_ms = round((time.perf_counter() - t0_post) * 1000, 2)

        logger.info(
            "Lexical retrieval latency breakdown for '%s': lock_wait=%.2fms, conn_acquire=%.2fms, "
            "sql_exec=%.2fms, post_process=%.2fms, total_db=%.2fms, raw_rows=%d, scored_results=%d",
            clean_query,
            lock_wait_ms,
            conn_acquire_ms,
            sql_exec_ms,
            post_process_ms,
            retrieval_time_ms,
            len(raw_rows),
            len(scored_candidates),
        )

        # Document diversity: ensure multi-document coverage by capping at 2 chunks per record initially
        selected_candidates: List[Dict[str, Any]] = []
        record_chunk_counts: Dict[int, int] = {}
        for item in scored_candidates:
            rec_id = item["row"]["source_record_id"]
            if record_chunk_counts.get(rec_id, 0) < 2:
                selected_candidates.append(item)
                record_chunk_counts[rec_id] = record_chunk_counts.get(rec_id, 0) + 1
                if len(selected_candidates) == top_k:
                    break

        if len(selected_candidates) < top_k:
            for item in scored_candidates:
                if item not in selected_candidates:
                    selected_candidates.append(item)
                    if len(selected_candidates) == top_k:
                        break

        # Slice to requested top_k and map into typed schema items
        results: List[RAGSearchResultItem] = []
        for rank_idx, item in enumerate(selected_candidates, start=1):
            row = item["row"]
            payload = row.get("source_payload")
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except Exception:
                    payload = {}

            meta = row.get("chunk_metadata") or {}
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}

            title = self._extract_title(payload, row)
            date_str = self._extract_date(payload)

            res_item = RAGSearchResultItem(
                chunk_id=int(row["chunk_id"]),
                source_record_id=int(row["source_record_id"]),
                chunk_text=str(row.get("chunk_text") or ""),
                page_number=row.get("page_number"),
                chunk_index=row.get("chunk_index"),
                similarity_score=None,  # Null for lexical retrieval
                distance=None,          # Null for lexical retrieval
                lexical_score=item["score"],
                match_type=item["match_type"],
                matched_terms=item["matched_terms"],
                clean_excerpt=item["clean_excerpt"],
                rank=rank_idx,
                document_id=row.get("document_id"),
                case_id=row.get("case_id"),
                source_schema=row.get("source_schema"),
                source_table=row.get("source_table"),
                source_url=row.get("source_url"),
                title=title,
                date=date_str,
                metadata=meta if isinstance(meta, dict) else {},
            )
            results.append(res_item)

        # Store in cache
        self.cache.set(clean_query, top_k, results, retrieval_time_ms)

        return results, 0.0, retrieval_time_ms

    def count_cases_by_month_year(self, month: int, year: int) -> Dict[str, Any]:
        """Aggregate total court cases decided or ordered in a given month and year."""
        t0 = time.perf_counter()
        month_str = f"{year:04d}-{month:02d}"
        pattern = f"{month_str}%"
        total = 0
        sample_cases: List[Dict[str, Any]] = []

        try:
            with self.db.get_cursor(dict_cursor=True) as cur:
                cur.execute("SET LOCAL statement_timeout = '4000ms';")
                cur.execute(
                    """
                    SELECT COUNT(*) AS total
                    FROM rag.source_records
                    WHERE (
                        source_payload->>'order_judgment_date' LIKE %s
                        OR source_payload->>'date' LIKE %s
                    );
                    """,
                    [pattern, pattern],
                )
                row = cur.fetchone()
                if row:
                    total = row.get("total", 0)

                cur.execute(
                    """
                    SELECT 
                        record_id,
                        source_payload->>'case_number' AS case_number,
                        COALESCE(source_payload->>'order_judgment_date', source_payload->>'date') AS date,
                        source_payload->>'petitioner' AS petitioner,
                        source_payload->>'respondent' AS respondent
                    FROM rag.source_records
                    WHERE (
                        source_payload->>'order_judgment_date' LIKE %s
                        OR source_payload->>'date' LIKE %s
                    )
                    ORDER BY COALESCE(source_payload->>'order_judgment_date', source_payload->>'date') ASC, record_id ASC
                    LIMIT 5;
                    """,
                    [pattern, pattern],
                )
                for r in cur.fetchall():
                    sample_cases.append({
                        "case_number": r.get("case_number") or f"Record {r.get('record_id')}",
                        "date": r.get("date") or "N/A",
                        "petitioner": r.get("petitioner") or "Petitioner",
                        "respondent": r.get("respondent") or "Respondent",
                    })
        except Exception as exc:
            logger.error("Error executing count_cases_by_month_year: %s", exc)
            raise LexicalRetrievalError(f"Database error during case aggregation: {exc}") from exc

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "total_cases": total,
            "month": month,
            "month_name": MONTH_NAMES.get(month, str(month)),
            "year": year,
            "sample_cases": sample_cases,
            "latency_ms": latency_ms,
        }

    def list_cases_by_month_year(self, month: int, year: int, limit: int = 20) -> Dict[str, Any]:
        """List court cases decided or ordered in a given month and year up to limit."""
        t0 = time.perf_counter()
        month_str = f"{year:04d}-{month:02d}"
        pattern = f"{month_str}%"
        cases: List[Dict[str, Any]] = []
        total_cases = 0

        try:
            with self.db.get_cursor(dict_cursor=True) as cur:
                cur.execute("SET LOCAL statement_timeout = '4000ms';")
                cur.execute(
                    """
                    SELECT COUNT(*) AS total
                    FROM rag.source_records
                    WHERE (
                        source_payload->>'order_judgment_date' LIKE %s
                        OR source_payload->>'date' LIKE %s
                    );
                    """,
                    [pattern, pattern],
                )
                row = cur.fetchone()
                if row:
                    total_cases = row.get("total", 0)

                cur.execute(
                    """
                    SELECT 
                        record_id,
                        source_payload->>'case_number' AS case_number,
                        COALESCE(source_payload->>'order_judgment_date', source_payload->>'date') AS date,
                        source_payload->>'petitioner' AS petitioner,
                        source_payload->>'respondent' AS respondent,
                        source_payload->>'title' AS title
                    FROM rag.source_records
                    WHERE (
                        source_payload->>'order_judgment_date' LIKE %s
                        OR source_payload->>'date' LIKE %s
                    )
                    ORDER BY COALESCE(source_payload->>'order_judgment_date', source_payload->>'date') ASC, record_id ASC
                    LIMIT %s;
                    """,
                    [pattern, pattern, limit],
                )
                for r in cur.fetchall():
                    cases.append({
                        "record_id": r.get("record_id"),
                        "case_number": r.get("case_number") or f"Record {r.get('record_id')}",
                        "date": r.get("date") or "N/A",
                        "petitioner": r.get("petitioner") or "Petitioner",
                        "respondent": r.get("respondent") or "Respondent",
                        "title": r.get("title"),
                    })
        except Exception as exc:
            logger.error("Error executing list_cases_by_month_year: %s", exc)
            raise LexicalRetrievalError(f"Database error during case listing: {exc}") from exc

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "cases": cases,
            "total_cases": total_cases,
            "returned_count": len(cases),
            "limit": limit,
            "month": month,
            "month_name": MONTH_NAMES.get(month, str(month)),
            "year": year,
            "latency_ms": latency_ms,
        }


# Module-level instance helper
_lexical_service_instance: Optional[LexicalRetrievalService] = None


def get_lexical_retrieval_service() -> LexicalRetrievalService:
    """Return default LexicalRetrievalService instance."""
    global _lexical_service_instance
    if _lexical_service_instance is None:
        _lexical_service_instance = LexicalRetrievalService()
    return _lexical_service_instance
