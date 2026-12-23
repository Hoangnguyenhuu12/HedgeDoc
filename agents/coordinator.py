from typing import Any, Dict, List, Optional, Sequence
from .frontdesk_agent import FrontdeskAgent
from .research_agent import ResearchAgent
from .language_utils import (
    detect_language,
    match_target_document,
    clean_doc_title,
    is_clarification_context,
    is_generic_summary,
    resolve_document_from_context,
    split_followups
)
from HedgeDoc.services.rag_client import RAGClient, SharedDocument


class MultiAgentCoordinator:
    """Sends each question to the Frontdesk (about HedgeDoc) or Research agent (about the documents)."""

    def __init__(
        self,
        frontdesk_agent: Optional[FrontdeskAgent] = None,
        research_agent: Optional[ResearchAgent] = None,
        rag_client: Optional[RAGClient] = None
    ):
        self.rag_client = rag_client or RAGClient()
        self.research_agent = research_agent or ResearchAgent(rag_client=self.rag_client)
        self.frontdesk_agent = frontdesk_agent or FrontdeskAgent()

    def _get_catalog_suggestions(self, indexed_docs: List[Dict[str, Any]], lang: str = "vi") -> List[str]:
        """Suggested questions based on the documents at hand."""
        if not indexed_docs:
            return ["How to add documents"] if lang == "en" else ["Cách thêm tài liệu"]
        verb = "Summarize" if lang == "en" else "Tóm tắt"
        return [f"{verb} {clean_doc_title(d.get('file_name', ''))}" for d in indexed_docs[:3]]

    def process(self, query: str, **kwargs) -> Dict[str, Any]:
        """Same as process_stream, but returns the finished text as `answer`."""
        result = self.process_stream(query, **kwargs)
        result["answer"] = "".join(result.pop("stream"))
        return result

    def process_stream(
        self,
        query: str,
        top_k: int = 4,
        chat_history: Optional[List[Dict[str, str]]] = None,
        indexed_docs: Optional[List[Dict[str, Any]]] = None,
        doc_name: Optional[str] = None,
        tuning: Optional[Dict[str, Any]] = None,
        shared: Sequence[SharedDocument] = (),
        share: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Answers a question, optionally from one document only: doc_name, which is one of the shared
        documents if share is its key.
        Returns:
            Dict with citations, stream (generator of text), suggested_followups and agent_route.
            suggested_followups may gain entries until the stream is finished.
        """
        if indexed_docs is None:
            indexed_docs = self.rag_client.list_indexed_documents()
        indexed_docs = indexed_docs + [{"file_name": d.file_name, "share": d.key} for d in shared]
        clients = {d.key: d.client for d in shared}
        lang = detect_language(query)

        def written(stream, followups):
            """The answer without its suggested questions; a small model sometimes writes nothing else."""
            empty = True
            for token in split_followups(stream, followups):
                empty = empty and not token.strip()
                yield token
            if empty:
                yield (
                    "I found no information about this in your documents. Try asking it another way." if lang == "en"
                    else "Mình không tìm thấy thông tin này trong tài liệu. Bạn thử hỏi cách khác nhé."
                )

        def reply(route, text=None, stream=None, citations=(), followups=()):
            followups = list(followups)
            return {
                "agent_route": route,
                "citations": list(citations),
                "stream": iter([text]) if stream is None else written(stream, followups),
                "suggested_followups": followups
            }

        target = resolve_document_from_context(query, chat_history, indexed_docs)
        if doc_name:
            target = next((d for d in indexed_docs if d.get("file_name") == doc_name and d.get("share") == share), None)

        if target and not doc_name and is_clarification_context(chat_history):
            intent = "document_summary"  # the user picked a document from the list we offered
        else:
            intent = self.frontdesk_agent.classify_intent(query)

        def ask(key, action):
            """Has the agent of the store with the document do something, and says whose the passages are."""
            if key is None:
                return action(self.research_agent)
            result = action(ResearchAgent(clients[key]))
            return {**result, "citations": [{**c, "share": key} for c in result["citations"]]}

        catalog = self._get_catalog_suggestions(indexed_docs, lang)
        if intent == "frontdesk_chat":
            return reply(
                "frontdesk_direct",
                self.frontdesk_agent.respond_conversational(query, indexed_docs),
                followups=catalog
            )
        if intent == "platform_capabilities":
            return reply("platform_capabilities", self.frontdesk_agent.respond_scan_quality(query))
        if not indexed_docs:
            return reply("frontdesk_guidance", self.frontdesk_agent.respond_not_found(query, []), followups=catalog)

        if intent == "document_summary":
            generic = is_generic_summary(query)
            if not target and generic and len(indexed_docs) == 1:
                target = indexed_docs[0]
            # With a document chosen by hand, a summary "of something" is about that topic, not the whole file
            if target and (generic or not doc_name):
                res = ask(target.get("share"), lambda agent: agent.stream_summarize_document(
                    target["file_name"], lang=lang, tuning=tuning
                ))
                if res["stream"]:
                    return reply("document_summary", stream=res["stream"], citations=res["citations"])
            elif generic:
                return reply(
                    "frontdesk_clarification",
                    "Which document would you like me to summarize?" if lang == "en"
                    else "Bạn muốn tóm tắt tài liệu nào?",
                    followups=catalog
                )

        res = ask(share if doc_name else None, lambda agent: agent.stream_research(
            query=self.frontdesk_agent.strip_courtesy(query),
            top_k=top_k,
            chat_history=chat_history,
            doc_name=doc_name,
            tuning=tuning,
            shared=() if doc_name else shared
        ))
        if res["stream"]:
            return reply("research_specialist", stream=res["stream"], citations=res["citations"])
        return reply(
            "frontdesk_guidance",
            self.frontdesk_agent.respond_not_found(query, indexed_docs, matched_doc=target if doc_name else None),
            followups=catalog
        )
