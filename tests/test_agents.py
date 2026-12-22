"""
Unit and integration tests for HedgeDoc Multi-Agent Collaborative System.
Tests FrontdeskAgent, MultiAgentCoordinator, and Language Mirroring / Context Memory.
"""

import pytest
from typing import Dict, Any, List

from HedgeDoc.agents.frontdesk_agent import FrontdeskAgent
from HedgeDoc.agents.coordinator import MultiAgentCoordinator
from HedgeDoc.agents.language_utils import (
    detect_language,
    is_summarization_query,
    is_clarification_context,
    resolve_document_from_context,
    clean_doc_title,
    match_target_document,
    split_followups
)


@pytest.fixture
def sample_indexed_docs() -> List[Dict[str, Any]]:
    return [
        {"file_name": "Ca phe cung Tony.pdf", "chunk_count": 38},
        {"file_name": "Hoang Tu Be.pdf", "chunk_count": 15},
        {"file_name": "Khao sat thi truong 2026.docx", "chunk_count": 22}
    ]


class TestFrontdeskAgent:
    """Test suite for FrontdeskAgent intent classification and guidance."""

    def test_classify_intent_greetings(self):
        agent = FrontdeskAgent()
        assert agent.classify_intent("Xin chào bạn") == "frontdesk_chat"
        assert agent.classify_intent("Hello there!") == "frontdesk_chat"
        assert agent.classify_intent("Bạn là ai và có thể làm gì?") == "frontdesk_chat"
        assert agent.classify_intent("Who are you?") == "frontdesk_chat"
        assert agent.classify_intent("Hướng dẫn cách sử dụng hệ thống") == "frontdesk_chat"
        assert agent.classify_intent("How do I upload documents?") == "frontdesk_chat"

    def test_classify_intent_platform_capabilities(self):
        agent = FrontdeskAgent()
        assert agent.classify_intent("Kiểm định chất lượng tài liệu scan") == "platform_capabilities"
        assert agent.classify_intent("Hệ thống đo độ nét và độ tương phản thế nào?") == "platform_capabilities"
        assert agent.classify_intent("Tiêu chuẩn OCR readiness là gì?") == "platform_capabilities"
        assert agent.classify_intent("Explain document quality gate and sharpness metrics") == "platform_capabilities"

    def test_classify_intent_document_summary(self):
        agent = FrontdeskAgent()
        assert agent.classify_intent("Tóm tắt nội dung tài liệu") == "document_summary"
        assert agent.classify_intent("Tóm tắt cuốn Cà phê cùng Tony") == "document_summary"
        assert agent.classify_intent("Tổng quan nội dung chính cuốn sách này") == "document_summary"
        assert agent.classify_intent("Summarize this document") == "document_summary"
        assert agent.classify_intent("What is the Little Prince about?") == "document_summary"

    def test_classify_intent_document_research(self):
        agent = FrontdeskAgent()
        assert agent.classify_intent("Tony khuyên học tiếng Anh như thế nào?") == "document_research"
        assert agent.classify_intent("Hoàng tử bé đã gặp những ai trên các tiểu tinh cầu?") == "document_research"
        assert agent.classify_intent("What is the fox's secret in chapter 21?") == "document_research"

    @pytest.mark.parametrize("question", [
        "Làm sao để xin nghỉ phép?",
        "Hướng dẫn chi tiết quy trình thanh toán",
        "Tài liệu nào nói về doanh thu?",
        "Chào bạn, nghỉ phép bao nhiêu ngày?",
        "Help desk phone number?",
        "Tài liệu này quy định nghỉ phép bao nhiêu ngày?",
        "Độ tương phản của màn hình là bao nhiêu?",
        "Chi nhánh nào doanh thu cao nhất?",
    ])
    def test_ordinary_questions_are_searched(self, question):
        assert FrontdeskAgent().classify_intent(question) == "document_research"

    def test_respond_not_found_with_matched_doc(self, sample_indexed_docs):
        agent = FrontdeskAgent()
        matched = sample_indexed_docs[0]
        # Vietnamese
        resp_vi = agent.respond_not_found("đầu tư bất động sản", sample_indexed_docs, matched_doc=matched)
        assert clean_doc_title(matched["file_name"]) in resp_vi
        assert "đầu tư bất động sản" in resp_vi

        # English
        resp_en = agent.respond_not_found("What is the cryptocurrency investment strategy?", sample_indexed_docs, matched_doc=matched)
        assert clean_doc_title(matched["file_name"]) in resp_en
        assert "cryptocurrency investment strategy" in resp_en

    def test_respond_not_found_empty_kb(self):
        agent = FrontdeskAgent()
        # Vietnamese empty
        resp_vi = agent.respond_not_found("tỷ giá hối đoái", indexed_docs=[], matched_doc=None)
        assert "chưa có tài liệu nào" in resp_vi

        # English empty
        resp_en = agent.respond_not_found("What are the current exchange rates?", indexed_docs=[], matched_doc=None)
        assert "currently empty" in resp_en

    def test_respond_not_found_with_doc_list(self, sample_indexed_docs):
        agent = FrontdeskAgent()
        resp = agent.respond_not_found("công thức hóa học", sample_indexed_docs, matched_doc=None)
        assert "công thức hóa học" in resp


class TestMultiAgentCoordinator:
    """Test suite for MultiAgentCoordinator routing, catalog suggestions, and multi-turn memory."""

    def test_catalog_suggestions(self, sample_indexed_docs):
        coord = MultiAgentCoordinator()
        # Vietnamese suggestions
        sug_vi = coord._get_catalog_suggestions(sample_indexed_docs, lang="vi")
        assert len(sug_vi) == 3
        assert any("Tóm tắt" in s for s in sug_vi)

        # English suggestions
        sug_en = coord._get_catalog_suggestions(sample_indexed_docs, lang="en")
        assert len(sug_en) == 3
        assert any("Summarize" in s for s in sug_en)

        # Empty knowledge base suggestions
        empty_sug_vi = coord._get_catalog_suggestions([], lang="vi")
        assert len(empty_sug_vi) >= 1
        assert "Cách thêm tài liệu" in empty_sug_vi

    def test_failure_is_not_reported_as_not_found(self, sample_indexed_docs):
        class BrokenClient:
            def stream_query(self, **kwargs):
                raise ConnectionError("Ollama is off")

        coord = MultiAgentCoordinator(rag_client=BrokenClient())
        with pytest.raises(ConnectionError):
            coord.process("Nghỉ phép bao nhiêu ngày?", indexed_docs=sample_indexed_docs)

    def test_chosen_document_limits_the_search(self, sample_indexed_docs):
        asked = {}

        class Client:
            def stream_query(self, **kwargs):
                asked.update(kwargs)
                return [{"source": "Hoang Tu Be.pdf", "page": 1, "text": "x"}], iter(["Xong."])

        coord = MultiAgentCoordinator(rag_client=Client())
        res = coord.process("Chào bạn, con cáo nói gì?", indexed_docs=sample_indexed_docs, doc_name="Hoang Tu Be.pdf")
        assert res["answer"] == "Xong."
        assert asked["doc_name"] == "Hoang Tu Be.pdf"
        assert asked["query_text"] == "con cáo nói gì?"

    def test_answer_with_only_suggestions_is_not_empty(self, sample_indexed_docs):
        class Client:
            def stream_query(self, **kwargs):
                return [{"source": "Hoang Tu Be.pdf", "page": 1, "text": "x"}], iter(["Gợi ý tra cứu tiếp:\n- Con cáo là ai?"])

        res = MultiAgentCoordinator(rag_client=Client()).process("con cáo", indexed_docs=sample_indexed_docs)
        assert "không tìm thấy" in res["answer"]
        assert res["suggested_followups"] == ["Con cáo là ai?"]

    def test_unnamed_summary_asks_which_document(self, sample_indexed_docs):
        res = MultiAgentCoordinator().process("Tóm tắt tài liệu", indexed_docs=sample_indexed_docs)
        assert res["agent_route"] == "frontdesk_clarification"
        history = [{"role": "assistant", "content": res["answer"]}]
        assert is_clarification_context(history)

    def test_multi_turn_clarification_resolution(self, sample_indexed_docs):
        coord = MultiAgentCoordinator()
        chat_history = [
            {"role": "user", "content": "Tóm tắt nội dung tài liệu"},
            {
                "role": "assistant",
                "content": (
                    "Hiện tại trong kho tri thức đang có các tài liệu sau:\n\n"
                    "1. **Ca Phe Cung Tony** (38 đoạn véc-tơ)\n"
                    "2. **Hoang Tu Be** (15 đoạn véc-tơ)\n\n"
                    "Bạn muốn tôi tóm tắt cuốn sách hay tài liệu nào trong số trên? Vui lòng chọn bên dưới hoặc cho tôi biết tên tác phẩm bạn quan tâm."
                )
            }
        ]

        # Verify clarification detector
        assert is_clarification_context(chat_history) is True

        # Test resolving ordinal 'cuốn thứ nhất'
        target_first = resolve_document_from_context("cuốn thứ nhất", chat_history, sample_indexed_docs)
        assert target_first is not None
        assert target_first["file_name"] == "Ca phe cung Tony.pdf"

        # Test resolving ordinal 'cuốn 2'
        target_second = resolve_document_from_context("cuốn 2", chat_history, sample_indexed_docs)
        assert target_second is not None
        assert target_second["file_name"] == "Hoang Tu Be.pdf"

        # Test resolving short keyword 'Tony'
        target_tony = resolve_document_from_context("Tony", chat_history, sample_indexed_docs)
        assert target_tony is not None
        assert target_tony["file_name"] == "Ca phe cung Tony.pdf"

        # Test resolving short keyword 'Hoàng tử bé'
        target_prince = resolve_document_from_context("Hoàng tử bé", chat_history, sample_indexed_docs)
        assert target_prince is not None
        assert target_prince["file_name"] == "Hoang Tu Be.pdf"


class TestLanguageUtils:
    """Test suite for language_utils helpers."""

    def test_detect_language(self):
        assert detect_language("Xin chào HedgeDoc, bạn có thể giúp tôi được không?") == "vi"
        assert detect_language("Hello HedgeDoc, can you summarize this document for me?") == "en"

    def test_match_uses_whole_words(self):
        docs = [{"file_name": "bao_cao_kinh_doanh.xlsx"}, {"file_name": "quy_che.docx"}]
        assert match_target_document("Doanh số tháng này?", [docs[1]]) is None
        assert match_target_document("Tóm tắt báo cáo kinh doanh", docs) == docs[0]
        same = [{"file_name": "hop_dong_2024.pdf"}, {"file_name": "hop_dong_2025.pdf"}]
        assert match_target_document("Tóm tắt hợp đồng", same) is None

    def test_followups_are_cut_from_the_answer(self):
        answer = "Nghỉ **12 ngày**.\n\nGợi ý khác nhau.\n**GỢI Ý TRA CỨU TIẾP:**\n- Nghỉ ốm mấy ngày?\n- Ai duyệt đơn?\n"
        for size in (1, 7, len(answer)):
            found = []
            text = "".join(split_followups((answer[i:i + size] for i in range(0, len(answer), size)), found))
            assert text == "Nghỉ **12 ngày**.\n\nGợi ý khác nhau.\n"
            assert found == ["Nghỉ ốm mấy ngày?", "Ai duyệt đơn?"]

    def test_followups_under_a_reworded_heading(self):
        answer = 'Có 5 mục.\n\nCác câu hỏi mà các đoạn trích trả lời được:\n\n1. "Nghỉ ốm mấy ngày?"\n2. "Ai duyệt đơn (WFH)?"\n'
        for size in (1, 9, len(answer)):
            found = []
            text = "".join(split_followups((answer[i:i + size] for i in range(0, len(answer), size)), found))
            assert text == "Có 5 mục.\n\n"
            assert found == ["Nghỉ ốm mấy ngày?", "Ai duyệt đơn (WFH)?"]

    def test_clean_doc_title(self):
        assert clean_doc_title("10048-Ca-phe-cung-Tony-thuviensach.vn.pdf") == "Ca phe cung Tony"
        assert clean_doc_title("Hoang_Tu_Be_doc.pdf") == "Hoang Tu Be"
