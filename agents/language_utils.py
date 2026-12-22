"""
Language utility for dynamic Language Mirroring in HedgeDoc.
Detects English vs Vietnamese to automatically adapt all agent responses.
"""

import re
from typing import Any, Dict, Iterable, Iterator, List, Optional


def detect_language(text: str) -> str:
    """
    Detects whether the input text is English ('en') or Vietnamese ('vi').
    Balances Vietnamese diacritics and common vocabulary sets so foreign names or loan words
    (e.g., Saint-Exupéry, café) in English sentences don't misclassify as Vietnamese.
    """
    if not text:
        return "vi"
    t = text.lower().strip()

    # English stopword / structural vocabulary
    en_words = {
        "who", "what", "where", "when", "why", "how", "is", "are", "was", "were",
        "the", "a", "an", "in", "on", "at", "to", "for", "of", "with", "by",
        "can", "could", "should", "would", "do", "does", "did", "have", "has",
        "you", "your", "i", "me", "my", "we", "our", "they", "them", "their",
        "this", "that", "these", "those", "it", "its", "tell", "summarize",
        "explain", "show", "list", "give", "help", "hello", "hi", "hey",
        "thanks", "thank", "please", "document", "documents", "about",
        "read", "find", "search", "name", "author", "content", "and", "or",
        "not", "from", "which", "will", "would", "any", "all", "book", "system"
    }

    # Vietnamese vocabulary (with and without diacritics)
    vi_words = {
        "ban", "bạn", "la", "là", "ai", "toi", "tôi", "gi", "gì", "sao", "khong", "không",
        "co", "có", "giup", "giúp", "chao", "chào", "xin", "duoc", "được", "tai", "tại",
        "lieu", "liệu", "nay", "này", "nhu", "như", "the", "thế", "nao", "nào",
        "sach", "sách", "bao", "nhieu", "nhiều", "o", "ở", "dau", "đâu", "khi",
        "trong", "kho", "cua", "của", "va", "và", "nhung", "những", "cho",
        "voi", "với", "lam", "làm", "ve", "về", "doc", "đọc", "tim", "tìm"
    }

    words = re.findall(r"\b[\w\'-]+\b", t)
    token_set = set(words)
    en_count = len(token_set.intersection(en_words))
    vi_count = len(token_set.intersection(vi_words))

    # Vietnamese-specific diacritics
    vi_chars = set("àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ")
    vi_char_count = sum(1 for c in t if c in vi_chars)

    # 1. If strongly English vocabulary dominates
    if en_count >= 2 and en_count > vi_count:
        return "en"

    # 2. If substantial Vietnamese diacritics and not clearly English
    if vi_char_count >= 2 and vi_count >= en_count:
        return "vi"
    if vi_char_count > 0 and en_count == 0:
        return "vi"

    # 3. Fallback based on relative counts
    if en_count > vi_count:
        return "en"
    if vi_count > en_count:
        return "vi"

    return "en" if en_count > 0 else "vi"


def strip_vietnamese_accents(text: str) -> str:
    """Removes Vietnamese tone marks and special characters for fuzzy matching."""
    if not text:
        return ""
    import unicodedata
    nfkd_form = unicodedata.normalize('NFKD', text)
    only_ascii = "".join([c for c in nfkd_form if not unicodedata.combining(c)])
    return only_ascii.replace('đ', 'd').replace('Đ', 'D').lower().strip()


def clean_doc_title(file_name: str) -> str:
    """Extracts a human-friendly book/document title from file name."""
    if not file_name:
        return ""
    name = re.sub(r"\.[a-zA-Z0-9]+$", "", file_name)  # remove extension
    name = re.sub(r"^\d+[-_]", "", name)  # remove leading ID numbers like 10048-
    name = re.sub(r"[-_]thuviensach\.vn", "", name, flags=re.IGNORECASE)
    name = re.sub(r"[-_]doc$", "", name, flags=re.IGNORECASE)
    name = name.replace("-", " ").replace("_", " ").strip()
    return name.title() if name.islower() else name


def is_summarization_query(query: str) -> bool:
    """Detects whether user is requesting a book/document summary or broad overview."""
    q = strip_vietnamese_accents(query)
    patterns = [
        r"\btom tat\b",
        r"\btong quan\b",
        r"\bnoi dung chinh\b",
        r"\bnoi dung cuon\b",
        r"\bnoi dung sach\b",
        r"\bnoi ve gi\b",
        r"\bco gi hay\b",
        r"\bgioi thieu sach\b",
        r"\bsummarize\b",
        r"\bsummary\b",
        r"\bwhat is .* about\b",
        r"\boverview\b",
    ]
    return any(re.search(p, q) for p in patterns)


# Words that say "a document" without saying which one, or carry no meaning on their own
_GENERIC_WORDS = set(
    "tom tat tong quan noi dung chinh cuon sach tai lieu file van ban nay do kia giup cho toi minh em hay ve cua "
    "cac nhung nhat thu mot cai la gi co the duoc voi va trong tren theo su viec ngan gon chi tiet day du "
    "toan bo tat ca gioi thieu gi hay khong nhe a di xin vui long y diem "
    "summarize summary overview document book this the a an of what is about me for please main content"
    .split()
)


def is_generic_summary(query: str) -> bool:
    """True when a summary request names no topic ("Tóm tắt tài liệu này giúp tôi")."""
    return all(w in _GENERIC_WORDS for w in re.findall(r"\w+", strip_vietnamese_accents(query)))


def match_target_document(query: str, indexed_docs: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Finds which indexed document the user is referring to based on whole words of its title.
    Returns matched document dict, or None if ambiguous/not found.
    """
    if not indexed_docs:
        return None

    q_norm = strip_vietnamese_accents(query)
    q_words = re.findall(r"\w+", q_norm)
    q_phrase = f" {' '.join(q_words)} "

    scored = []
    for doc in indexed_docs:
        t_words = re.findall(r"\w+", strip_vietnamese_accents(clean_doc_title(doc.get("file_name", ""))))
        t_phrase = f" {' '.join(t_words)} "
        matched = {w for w in t_words if len(w) > 1 and w in q_words and w not in _GENERIC_WORDS}

        if t_words and t_phrase in q_phrase:
            score = 100 + len(t_phrase)
        elif len(q_norm) >= 3 and q_phrase.strip() and q_phrase in t_phrase:
            score = 80
        elif len(matched) >= 2 or any(len(w) >= 4 and not w.isdigit() for w in matched):
            score = len(matched) * 10
        else:
            score = 0
        scored.append((score, doc))

    best_score = max(score for score, _ in scored)
    best = [doc for score, doc in scored if score == best_score]
    if best_score > 0 and len(best) == 1:
        return best[0]

    # If only 1 indexed document and query asks 'sách này' or 'tài liệu này'
    generic_refs = ["sach nay", "tai lieu nay", "cuon sach nay", "cuon nay", "this book", "this document"]
    if any(r in q_norm for r in generic_refs):
        if len(indexed_docs) == 1:
            return indexed_docs[0]

    return None


_FOLLOWUP_HEADINGS = (
    "gợi ý tra cứu", "gợi ý câu hỏi", "gợi ý khai thác", "câu hỏi gợi ý",
    "follow-up", "suggested question",
    # The model sometimes repeats the wording of the summary prompt instead of its heading
    "các câu hỏi mà các đoạn trích", "câu hỏi mà các đoạn trích", "câu hỏi cụ thể mà",
    "questions that the passages", "specific follow-up"
)


def split_followups(stream: Iterable[str], followups: List[str]) -> Iterator[str]:
    """
    Passes the answer through and cuts off the "suggested questions" section the model adds at the end.
    The questions found there are appended to `followups` once the stream is finished.
    """
    line, tail = "", None  # `line` holds text back only while it may still become such a heading
    for token in stream:
        if tail is not None:
            tail += token
            continue
        line += token
        while tail is None and line:
            head, newline, rest = line.partition("\n")
            start = head.lower().lstrip("#*_ \t0123456789.)")
            if any(start.startswith(h) for h in _FOLLOWUP_HEADINGS):
                tail = line
            elif newline:
                yield head + newline
                line = rest
            elif any(h.startswith(start) for h in _FOLLOWUP_HEADINGS):
                break  # could still grow into a heading
            else:
                yield line
                line = ""
                break
    if tail is None:
        if line:
            yield line
    else:
        followups.extend(extract_followup_suggestions(tail)[:3])


def extract_followup_suggestions(text: str) -> List[str]:
    """Extracts 2-4 clean follow-up questions from LLM response text."""
    if not text:
        return []
    suggestions = []
    lines = text.split("\n")
    collecting = False

    for line in lines:
        line_clean = line.strip()
        lower_line = line_clean.lower()
        if any(h in lower_line for h in _FOLLOWUP_HEADINGS):
            collecting = True
            continue
        if collecting:
            match = re.match(r"^(?:[-*•]|\d+[.)])\s*(.+)$", line_clean)
            if match:
                sug = match.group(1).strip("[]\"'“”* ")
                if len(sug) > 6 and sug.endswith("?") and sug not in suggestions:
                    suggestions.append(sug)
            elif not line_clean:
                continue
            else:
                if line_clean.startswith("#") or line_clean.startswith("**"):
                    break
    return suggestions[:4]


def is_clarification_context(chat_history: Optional[List[Dict[str, str]]]) -> bool:
    """Detects if the previous assistant message asked user to choose a document to summarize or query."""
    if not chat_history:
        return False
    last_assistant = None
    for m in reversed(chat_history):
        if m.get("role") == "assistant":
            last_assistant = m.get("content", "")
            break
    if not last_assistant:
        return False
    c_lower = last_assistant.lower()
    markers = [
        "bạn muốn tóm tắt tài liệu nào",
        "tóm tắt cuốn sách hay tài liệu nào",
        "vui lòng chọn bên dưới hoặc cho tôi biết tên tác phẩm",
        "which document would you like me to summarize",
        "đang muốn tra cứu nội dung này trong tài liệu nào",
        "which document would you like to query"
    ]
    return any(m in c_lower for m in markers)


def resolve_document_from_context(
    query: str,
    chat_history: Optional[List[Dict[str, str]]],
    indexed_docs: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """
    Resolves target document from multi-turn conversational cues like:
    - Ordinals: 'cuốn thứ nhất', 'cuốn 1', 'cuốn đầu', 'số 2', '2', 'first', etc.
    - Shorthand book names: 'Tony', 'Hoàng tử bé', etc.
    """
    if not indexed_docs:
        return None

    q_norm = strip_vietnamese_accents(query.strip())

    # 1. Match numeric or ordinal references
    ordinal_map = {
        0: [
            r"^cuon\s+(thu\s+)?(1|nhat|dau|dau\s+tien)$",
            r"^so\s+1$",
            r"^1$",
            r"^tap\s+1$",
            r"^first(\s+one|\s+book)?$",
            r"^#1$"
        ],
        1: [
            r"^cuon\s+(thu\s+)?(2|hai|nhi)$",
            r"^so\s+2$",
            r"^2$",
            r"^tap\s+2$",
            r"^second(\s+one|\s+book)?$",
            r"^#2$"
        ],
        2: [
            r"^cuon\s+(thu\s+)?(3|ba)$",
            r"^so\s+3$",
            r"^3$",
            r"^tap\s+3$",
            r"^third(\s+one|\s+book)?$",
            r"^#3$"
        ]
    }

    for idx, patterns in ordinal_map.items():
        if idx < len(indexed_docs) and any(re.search(p, q_norm) for p in patterns):
            return indexed_docs[idx]

    # Dynamic match: cuốn 4, cuốn 5, số 4, 4...
    match_num = re.search(r"^(?:cuon\s+(?:thu\s+)?)?(\d+)$", q_norm)
    if match_num:
        try:
            num = int(match_num.group(1)) - 1
            if 0 <= num < len(indexed_docs):
                return indexed_docs[num]
        except (ValueError, IndexError):
            pass

    # 2. Match shorthand titles (e.g. 'Tony', 'Ca phe', 'Hoang tu be')
    matched = match_target_document(query, indexed_docs)
    if matched:
        return matched

    return None
