"""
Frontdesk Agent (User Guide).
Recognises what kind of question was asked, and answers questions about HedgeDoc itself.
"""

from typing import Any, Dict, List, Optional
import re
from .language_utils import detect_language, is_summarization_query, clean_doc_title

# A greeting or thank-you at the start of a message
_COURTESY = (
    r"^(?:(?:xin\s+)?chào|hi|hello|helo|hey|halo|alo|cảm ơn|cám ơn|thank you|thanks|tạm biệt|bye|goodbye)\b"
    r"(?:\s+(?:bạn|hedgedoc|there|em|anh|chị|nhé|nhiều|nha|ạ|you|so much|very much|buổi sáng|buổi chiều))*[\s,.!?]*"
)

# Questions about HedgeDoc itself. Each must fit the whole message, so that a question about a
# document that merely starts with the same words ("Làm sao để xin nghỉ phép?") is still searched.
_APP = r"(?:hedgedoc|hệ thống|ứng dụng|app|phần mềm|công cụ|trang)(?:\s+này)?"
_FILE = r"(?:tài liệu|file|tệp|documents?|files?)"
_END = r"(?:\s+(?:này|nhé|ạ|với|vậy|thế nào|như thế nào|ra sao|không|được không|cho tôi|to|here))*[\s.!?]*$"
_ABOUT_APP = [
    r"^(?:bạn là ai|bạn tên (?:là )?gì|bạn là gì|who are you|what are you|introduce yourself|tell me about yourself)\b",
    r"^(?:bạn|" + _APP + r") (?:có thể )?(?:làm được|làm|giúp được|giúp) (?:những )?(?:gì|việc gì)" + _END,
    r"^(?:what can you do|how can you help)\b",
    r"^(?:hướng dẫn|cách|làm sao để|làm thế nào để)\s*(?:cách\s+)?(?:sử dụng|dùng)(?:\s+" + _APP + r")?" + _END,
    r"^(?:hướng dẫn|cách|làm sao để|làm thế nào để)\s*(?:cách\s+)?(?:nạp|tải|thêm|upload)(?:\s+lên)?(?:\s+" + _FILE + r")?(?:\s+lên|\s+vào kho)?" + _END,
    r"^(?:how to use|how does it work|guide|help|hướng dẫn)[\s.!?]*$",
    r"^how (?:to|do i|can i) (?:upload|add|use)(?:\s+(?:a|my|the|this))?(?:\s+(?:" + _FILE + r"|app|hedgedoc))?" + _END,
]
_LIST_DOCS = [
    r"^(?:trong kho )?(?:đang )?có (?:những |các )?(?:gì|tài liệu nào|sách nào|tài liệu gì|file nào)(?:\s+trong kho)?" + _END,
    r"^trong kho có (?:những )?(?:gì|tài liệu nào|sách nào)" + _END,
    r"^(?:danh sách|liệt kê) (?:các )?" + _FILE + _END,
    r"^(?:list|show|what|which) " + _FILE + r"(?:\s+(?:do you have|are there|are available|in the store))?" + _END,
]
_SCAN_QUALITY = (
    r"(kiểm định chất lượng tài liệu|kiểm định tài liệu|chất lượng (?:bản )?scan|hệ thống đo độ|"
    r"(?:tiêu chuẩn|khả năng|bóc tách) ocr|quality gate|document quality|ocr (?:assessment|extraction))"
)


def _matches(patterns: List[str], text: str) -> bool:
    return any(re.search(p, text) for p in patterns)


class FrontdeskAgent:
    """Tells questions about HedgeDoc from questions about the documents, and answers the former."""

    @staticmethod
    def strip_courtesy(query: str) -> str:
        """The question without a leading greeting: "Chào bạn, nghỉ phép mấy ngày?" -> "nghỉ phép mấy ngày?"."""
        return re.sub(_COURTESY, "", query.strip(), flags=re.IGNORECASE).strip()

    def classify_intent(self, query: str) -> str:
        """Returns frontdesk_chat, platform_capabilities, document_summary or document_research."""
        q = self.strip_courtesy(query).lower()
        if not q or _matches(_ABOUT_APP, q) or _matches(_LIST_DOCS, q):
            return "frontdesk_chat"
        if re.search(_SCAN_QUALITY, q):
            return "platform_capabilities"
        if is_summarization_query(q):
            return "document_summary"
        return "document_research"

    def respond_conversational(self, query: str, indexed_docs: List[Dict[str, Any]]) -> str:
        """Answers greetings and questions about HedgeDoc in the language of the question."""
        q = self.strip_courtesy(query).lower()
        en = detect_language(query) == "en"

        if _matches(_LIST_DOCS, q):
            if not indexed_docs:
                return (
                    "There are no documents yet. Press **Thêm tài liệu** to add one." if en
                    else "Chưa có tài liệu nào. Bấm **Thêm tài liệu** để bắt đầu."
                )
            names = "\n".join(f"- {clean_doc_title(d['file_name'])}" for d in indexed_docs)
            return f"You have {len(indexed_docs)} documents:\n\n{names}" if en else f"Bạn đang có {len(indexed_docs)} tài liệu:\n\n{names}"

        if q:
            return (
                "I am **HedgeDoc**. I answer questions from your own documents and show the page each answer comes from.\n\n"
                "1. Press **Thêm tài liệu** and pick PDF, Word, Excel files or photos.\n"
                "2. Ask your question in the box below.\n"
                "3. Open a source under the answer to check it on the original page."
            ) if en else (
                "Mình là **HedgeDoc**. Mình trả lời câu hỏi dựa trên tài liệu của bạn và chỉ ra câu trả lời nằm ở trang nào.\n\n"
                "1. Bấm **Thêm tài liệu** rồi chọn file PDF, Word, Excel hoặc ảnh chụp.\n"
                "2. Gõ câu hỏi vào ô bên dưới.\n"
                "3. Bấm vào nguồn dưới câu trả lời để kiểm tra lại trên trang gốc."
            )

        if re.match(r"^(cảm ơn|cám ơn|thank)", query.strip().lower()):
            return "You're welcome!" if en else "Không có gì! Bạn cần tìm gì nữa cứ hỏi nhé."
        return (
            "Hello! What would you like to find in your documents?" if en
            else "Xin chào! Bạn muốn tìm gì trong tài liệu?"
        )

    def respond_scan_quality(self, query: str) -> str:
        """Explains what makes a scan readable."""
        if detect_language(query) == "en":
            return (
                "HedgeDoc checks every scan or photo when you add it. If it is too blurry to read, you are told right away.\n\n"
                "For the best result: shoot straight from above, in even light without shadows, and keep the whole page in frame."
            )
        return (
            "HedgeDoc tự kiểm tra mỗi bản scan hoặc ảnh chụp khi bạn thêm vào. Nếu quá mờ để đọc, bạn sẽ được báo ngay.\n\n"
            "Để đọc chính xác nhất: chụp thẳng từ trên xuống, đủ sáng, không có bóng đổ và lấy trọn trang giấy."
        )

    def respond_not_found(
        self,
        query: str,
        indexed_docs: List[Dict[str, Any]],
        matched_doc: Optional[Dict[str, Any]] = None
    ) -> str:
        """Says that nothing was found, in the query's language, and what to try next."""
        en = detect_language(query) == "en"
        if not indexed_docs:
            return (
                "There is nothing to search yet: your document list is currently empty. Press **Thêm tài liệu** to add one." if en
                else "Bạn chưa có tài liệu nào để tra cứu. Bấm **Thêm tài liệu** để bắt đầu."
            )
        where = f"**{clean_doc_title(matched_doc.get('file_name', ''))}**" if matched_doc else ("your documents" if en else "các tài liệu của bạn")
        if en:
            return f"I could not find anything about \"{query}\" in {where}. Try other words, or name the document you mean."
        return f"Mình chưa tìm thấy nội dung về \"{query}\" trong {where}. Bạn thử dùng từ khác, hoặc nói rõ tài liệu cần tìm nhé."
