"""
Where the documents of one person are, behind the same few methods for both kinds:
Space for the owner of the computer (plain files and an index on disk) and SealedSpace for everyone
else (encrypted on disk, readable only in memory and only while the person is signed in).
"""

import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Union

from HedgeDoc.server.accounts import User
from HedgeDoc.server.vault import Document, Vault
from HedgeDoc.services.rag_client import RAGClient
from HedgeDoc.workflows.document_pipeline import DocumentPipelineOrchestrator


@dataclass
class Space:
    """
    The documents of one person. A person's questions search their own store and, by name, the single
    documents that others share with them; never anything else of someone else's store.
    """
    user: User
    files: Path
    pipeline: DocumentPipelineOrchestrator

    def listed(self) -> Dict[str, str]:
        """Names of the documents, each with what a share calls it."""
        return {d["file_name"]: d["file_name"] for d in self.pipeline.list_indexed_documents()}

    def ready(self) -> DocumentPipelineOrchestrator:
        """The pipeline, with every document searchable."""
        return self.pipeline

    def original(self, name: str) -> Union[Path, bytes, None]:
        path = self.files / Path(name).name
        return path if path.is_file() else None

    def has_original(self, name: str) -> bool:
        return self.original(name) is not None

    def used(self, but: str = "") -> int:
        return sum(f.stat().st_size for f in self.files.iterdir() if f.name != but)

    def worker(self) -> DocumentPipelineOrchestrator:
        """What reads a new document."""
        return self.pipeline

    def keep(self, path: Path, worker: DocumentPipelineOrchestrator) -> None:
        """Takes in a file that the worker has read."""
        shutil.move(str(path), str(self.files / path.name))

    def remove(self, name: str) -> bool:
        """The original stays: the owner of the computer can get at that folder."""
        return self.pipeline.delete_document(name)


class SealedSpace:
    """The documents that `reader` added, or with `only` the one document of `user` with that id."""

    def __init__(self, user: User, reader: User, vault: Vault, only: Optional[str] = None):
        self.user, self.reader, self.vault, self.only = user, reader, vault, only
        self.pipeline = DocumentPipelineOrchestrator(rag_client=RAGClient(in_memory=True))
        self.seen = time.monotonic()
        self._loaded: Dict[str, tuple] = {}
        self._loading = threading.Lock()

    def documents(self) -> Dict[str, Document]:
        found = [self.vault.open(self.only, self.reader)] if self.only else self.vault.documents(self.reader)
        return {d.name: d for d in found if d}

    def listed(self) -> Dict[str, str]:
        return {name: d.id for name, d in self.documents().items()}

    def ready(self) -> DocumentPipelineOrchestrator:
        """Decrypts into memory what is not there yet, and drops what is gone."""
        with self._loading:
            client, documents = self.pipeline.rag_client, self.documents()
            for name in self._loaded.keys() - documents.keys():
                client.delete_document(name)
                del self._loaded[name]
            for name, d in documents.items():
                if self._loaded.get(name) == (d.id, d.version):
                    continue
                try:
                    index = self.vault.read(d, "index")
                except FileNotFoundError:  # a new version came in between
                    d = self.vault.open(d.id, self.reader)
                    if d is None:
                        continue
                    index = self.vault.read(d, "index")
                client.import_document(name, index)
                self._loaded[name] = (d.id, d.version)
        return self.pipeline

    def original(self, name: str) -> Union[Path, bytes, None]:
        d = self.documents().get(name)
        return self.vault.read(d, "file") if d else None

    def has_original(self, name: str) -> bool:
        return True  # it is always kept together with the document

    def used(self, but: str = "") -> int:
        return self.vault.size(self.user.id, self.listed().get(but, ""))

    def worker(self) -> DocumentPipelineOrchestrator:
        # Apart from the others, so that a new version is not searched before it is stored
        return DocumentPipelineOrchestrator(
            quality_client=self.pipeline.quality_client, ocr_client=self.pipeline.ocr_client,
            rag_client=RAGClient(in_memory=True)
        )

    def keep(self, path: Path, worker: DocumentPipelineOrchestrator) -> None:
        file, index = path.read_bytes(), worker.rag_client.export_document(path.name)
        old = self.documents().get(path.name)
        if old:
            self.vault.replace(old, file, index)
        elif self.only:
            raise PermissionError("The document is not shared any more")
        else:
            self.vault.add(self.reader, path.name, file, index)

    def remove(self, name: str) -> bool:
        self.vault.delete(self.documents()[name])
        return True
