"""A tiny, obviously fictional corpus + golden set for tests and the offline end-to-end demo.

The text is invented ("Sample Direction on Demo Deposit Accounts") and is NOT RBI regulation. Anything the
fake backend measures on it is SAMPLE DATA.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from niyam.evals.corpus import CorpusChunk, CorpusDocument, MemoryCorpus

_DOCS = [
    CorpusDocument(
        "sample-md-1",
        "master_direction",
        "Sample Direction on Demo Deposit Accounts (fictional)",
        "Department of Sample Regulation",
        date(2021, 4, 1),
        "https://example.invalid/md-1",
        "SAMPLE/2021/1",
    ),
    CorpusDocument(
        "sample-mc-2",
        "master_circular",
        "Sample Circular on Demo Lending Limits (fictional)",
        "Department of Sample Supervision",
        date(2018, 7, 1),
        "https://example.invalid/mc-2",
        "SAMPLE/2018/2",
    ),
    CorpusDocument(
        "sample-faq-3",
        "faq",
        "Sample FAQ on Demo Payment Cards (fictional)",
        "Department of Sample Payments",
        date(2024, 1, 15),
        "https://example.invalid/faq-3",
        None,
    ),
]

_TEXTS: dict[str, list[tuple[list[str], str]]] = {
    "sample-md-1": [
        (
            ["Chapter I", "1. Short title"],
            "These Directions shall be called the Sample Directions on Demo Deposit Accounts and they come into force "
            "on the date of issue. They apply to every demo bank that accepts demo deposits from the public.",
        ),
        (
            ["Chapter II", "2. Definitions"],
            "In these Directions a demo deposit account means an account opened by a resident individual with a demo "
            "bank in which the balance is repayable on demand. A small account means a demo deposit account whose "
            "aggregate credits do not exceed fifty thousand rupees in a financial year.",
        ),
        (
            ["Chapter III", "3. Opening of accounts"],
            "A demo bank shall complete customer verification before opening a demo deposit account. The bank shall "
            "verify the identity document and the address of the applicant, and shall record the date of verification.",
        ),
        (
            ["Chapter III", "4. Periodic updation"],
            "The bank shall carry out periodic updation of customer records at least once every eight years for low risk "
            "customers and at least once every two years for high risk customers. Where the customer does not respond "
            "within ninety days of the notice",
        ),
        (
            ["Chapter III", "4. Periodic updation"],
            "the bank may restrict the operations in the account until the records are updated. Restriction shall not apply to credits "
            "received from government welfare schemes.",
        ),
        (
            ["Chapter IV", "5. Interest"],
            "Interest on demo deposit accounts shall be paid at quarterly intervals at a rate decided by the board of the "
            "demo bank. The rate shall be uniform across all branches for the same balance band.",
        ),
    ],
    "sample-mc-2": [
        (
            ["Part A", "1. Exposure ceiling"],
            "The exposure of a demo lender to a single borrower shall not exceed fifteen per cent of its eligible capital "
            "base. The exposure to a group of connected borrowers shall not exceed twenty five per cent of the eligible "
            "capital base.",
        ),
        (
            ["Part A", "2. Reporting"],
            "A demo lender shall submit a quarterly return of large exposures to the supervisory department within "
            "twenty one days from the end of each quarter, in the format given in the annex.",
        ),
        (
            ["Part B", "3. Penal charges"],
            "Penal charges for non compliance with the material terms of a loan contract shall be reasonable and shall not "
            "be capitalised. No additional interest shall be added to the rate of interest charged on the advance.",
        ),
    ],
    "sample-faq-3": [
        (
            ["Q1. Can a demo card be issued without consent?"],
            "No. A demo card issuer shall not issue an unsolicited card or upgrade an existing card without the explicit "
            "consent of the applicant. Consent shall be recorded in writing or through a digital mode.",
        ),
        (
            ["Q2. When must a demo card be closed?"],
            "A request for closure of a demo card shall be honoured within seven working days, subject to payment of all "
            "dues by the cardholder. A delay attracts a penalty of five hundred rupees per day of delay.",
        ),
    ],
}


def sample_corpus() -> MemoryCorpus:
    chunks: list[CorpusChunk] = []
    cid = 100
    for doc_id, items in _TEXTS.items():
        pos = 0
        for ordinal, (path, text) in enumerate(items):
            cid += 1
            chunks.append(
                CorpusChunk(
                    cid,
                    doc_id,
                    ordinal,
                    path,
                    text,
                    len(text.split()) * 4 // 3,
                    char_start=pos,
                    char_end=pos + len(text),
                )
            )
            pos += len(text) + 1
    return MemoryCorpus(list(_DOCS), chunks)


SAMPLE_GOLDEN = [
    {
        "id": "s001",
        "type": "definition",
        "question": "What makes something count as a demo deposit account under the sample directions?",
        "gold": [
            {
                "document_id": "sample-md-1",
                "passage": "a demo deposit account means an account opened by a resident individual with a demo bank in which the balance is repayable on demand",
            }
        ],
        "reference_answer": "An account opened by a resident individual with a demo bank whose balance is repayable on demand.",
        "notes": "sample",
    },
    {
        "id": "s002",
        "type": "numeric",
        "question": "How often must records of low-risk customers be refreshed?",
        "gold": [
            {
                "document_id": "sample-md-1",
                "passage": "at least once every eight years for low risk customers and at least once every two years for high risk customers",
            }
        ],
        "reference_answer": "At least once every eight years (two years for high-risk customers).",
        "notes": "sample",
    },
    {
        "id": "s003",
        "type": "procedural",
        "question": "If a client ignores the updation notice, what can the bank do and after how long?",
        "gold": [
            {
                "document_id": "sample-md-1",
                "passage": "Where the customer does not respond within ninety days of the notice the bank may restrict the operations in the account until the records are updated.",
            }
        ],
        "reference_answer": "After ninety days without a response, the bank may restrict account operations until records are updated.",
        "notes": "sample; passage straddles two chunks",
    },
    {
        "id": "s004",
        "type": "multi_passage",
        "question": "What are the single and group borrower limits, and when is the large-exposure return due?",
        "gold": [
            {
                "document_id": "sample-mc-2",
                "passage": "shall not exceed fifteen per cent of its eligible capital base",
            },
            {"document_id": "sample-mc-2", "passage": "within twenty one days from the end of each quarter"},
        ],
        "reference_answer": "15% of eligible capital for a single borrower (25% for a group); the return is due within 21 days after quarter end.",
        "notes": "sample",
    },
    {
        "id": "s005",
        "type": "factual",
        "question": "Is it allowed to hand someone a card they never asked for?",
        "gold": [
            {
                "document_id": "sample-faq-3",
                "passage": "A demo card issuer shall not issue an unsolicited card or upgrade an existing card without the explicit consent of the applicant.",
            }
        ],
        "reference_answer": "No; cards cannot be issued or upgraded without the applicant's explicit consent.",
        "notes": "sample",
    },
    {
        "id": "s006",
        "type": "unanswerable",
        "question": "What is the maximum loan-to-value ratio for demo gold loans?",
        "gold": [],
        "reference_answer": "",
        "notes": "sample; no gold-loan content in the sample corpus",
    },
    {
        "id": "s007",
        "type": "unanswerable",
        "question": "Which form must a demo bank file to open an overseas branch?",
        "gold": [],
        "reference_answer": "",
        "notes": "sample",
    },
]


def write_sample_golden(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(q) for q in SAMPLE_GOLDEN) + "\n", encoding="utf-8")
    return path
