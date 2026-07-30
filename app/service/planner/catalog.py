"""Data-derived contract retrieval for the first Planner turn."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from app.Agent.plannerAgent import find_explicit_contract_ids
from app.schema.plannerAgent import PlannerContractCandidate
from app.service.planner.config import planner_candidate_top_k

_SEARCH_TOKEN_PATTERN = re.compile(r"[^\W_]+", flags=re.UNICODE)
_BM25_K1 = 1.2
_BM25_B = 0.75


@dataclass(frozen=True)
class ContractCatalogSnapshot:
    """Immutable in-process search index built from the current catalog."""

    contracts: tuple[PlannerContractCandidate, ...]
    term_frequencies: tuple[Counter[str], ...]
    document_lengths: tuple[int, ...]
    document_frequencies: dict[str, int]
    average_document_length: float


def _search_tokens(value: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    without_marks = "".join(
        character
        for character in normalized
        if not unicodedata.combining(character)
    )
    return tuple(_SEARCH_TOKEN_PATTERN.findall(without_marks))


def build_contract_catalog_snapshot(
    contracts: list[PlannerContractCandidate],
) -> ContractCatalogSnapshot:
    term_frequencies: list[Counter[str]] = []
    document_lengths: list[int] = []
    document_frequencies: Counter[str] = Counter()

    for contract in contracts:
        text = " ".join(
            str(value)
            for value in (
                contract.contract_id,
                contract.customer_id,
                contract.customer_name,
                contract.description,
                contract.status,
            )
            if value
        )
        frequencies = Counter(_search_tokens(text))
        term_frequencies.append(frequencies)
        document_lengths.append(sum(frequencies.values()))
        document_frequencies.update(frequencies.keys())

    average_length = (
        sum(document_lengths) / len(document_lengths)
        if document_lengths
        else 1.0
    )
    return ContractCatalogSnapshot(
        contracts=tuple(contracts),
        term_frequencies=tuple(term_frequencies),
        document_lengths=tuple(document_lengths),
        document_frequencies=dict(document_frequencies),
        average_document_length=max(average_length, 1.0),
    )


def retrieve_contract_candidates(
    message: str,
    catalog: ContractCatalogSnapshot,
    *,
    top_k: int | None = None,
) -> list[PlannerContractCandidate]:
    """Rank candidates with BM25 using only terms present in live catalog data."""

    limit = top_k if top_k is not None else planner_candidate_top_k()
    if not 1 <= limit <= 20:
        raise ValueError("top_k must be between 1 and 20")

    all_contracts = list(catalog.contracts)
    explicit_ids = set(find_explicit_contract_ids(message, all_contracts))
    selected_indexes = [
        index
        for index, contract in enumerate(catalog.contracts)
        if contract.contract_id in explicit_ids
    ]
    selected_set = set(selected_indexes)

    query_frequencies = Counter(_search_tokens(message))
    document_count = len(catalog.contracts)
    scored: list[tuple[float, str, int]] = []
    for index, contract in enumerate(catalog.contracts):
        if index in selected_set:
            continue

        frequencies = catalog.term_frequencies[index]
        document_length = catalog.document_lengths[index]
        score = 0.0
        for term, query_frequency in query_frequencies.items():
            term_frequency = frequencies.get(term, 0)
            if term_frequency == 0:
                continue

            document_frequency = catalog.document_frequencies.get(term, 0)
            inverse_document_frequency = math.log(
                1
                + (
                    document_count
                    - document_frequency
                    + 0.5
                )
                / (document_frequency + 0.5)
            )
            length_factor = (
                1
                - _BM25_B
                + _BM25_B
                * document_length
                / catalog.average_document_length
            )
            score += (
                query_frequency
                * inverse_document_frequency
                * term_frequency
                * (_BM25_K1 + 1)
                / (term_frequency + _BM25_K1 * length_factor)
            )

        if score > 0:
            scored.append((score, contract.contract_id, index))

    scored.sort(key=lambda item: (-item[0], item[1]))
    for _score, _contract_id, index in scored:
        if len(selected_indexes) >= limit:
            break
        selected_indexes.append(index)

    return [
        catalog.contracts[index]
        for index in selected_indexes[:limit]
    ]


__all__ = [
    "ContractCatalogSnapshot",
    "build_contract_catalog_snapshot",
    "retrieve_contract_candidates",
]

