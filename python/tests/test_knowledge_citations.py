"""對照題刻意讓來源命中與回答引用正確性分離。"""

import json

import pytest

from harness import knowledge
from harness import knowledge_eval as evaluation
from tests import conftest
from tests.test_knowledge_bases import write


@pytest.fixture
def plans(tmp_path):
    write(tmp_path / "A.md", "甲方案申請期限：七天。甲方案申請期限依本規定。")
    write(tmp_path / "B.md", "乙方案申請期限：十天。")
    return [
        knowledge.KnowledgeBase("plans", "方案", knowledge.Knowledge(tmp_path))
    ]


def question(keyword="七天", reference=""):
    return evaluation.Question(
        "q", "甲方案申請期限", ["A.md"], [keyword], reference
    )


@pytest.mark.parametrize("k", [1, 2])
async def test_more_documents_cannot_fix_wrong_source(plans, k):
    correct = await evaluation.check_question(plans, question(), top_k=k)
    wrong = await evaluation.check_question(plans, question("十天"), top_k=k)
    assert correct.passed and len(correct.hits) == k
    assert wrong.rank == 1 and not wrong.passed
    assert wrong.missing_keywords == ["十天"]
    assert evaluation.summarize([correct, wrong], k)["citationRate"] is None


@pytest.mark.parametrize(
    "answer",
    [
        "七天",
        "七天[99]",
        "七天[0]",
        "七天[1][-2]",
        "[1]。",
        "七天[1",
        "七天[1, 99]",
        "七天[1][3]",
        "七天[1][99",
        "七天[1,]",
        "七天[1-2]",
        "七天[2]",
        "七天[1](https://example.org)",
        "七天`[1]`",
        "七天\\[1]",
        "七天\n```\n[1]\n```",
        "七天[" + "9" * 5000 + "]",
    ],
)
async def test_rejects_invalid_or_unrelated_citations(plans, answer):
    model = conftest.FakeModel([conftest.text_response(answer)])
    result = await evaluation.check_question(plans, question(), 2, "m", model)
    assert result.rank == 1 and result.error is None
    assert not result.passed and result.citation_valid is False


@pytest.mark.parametrize(
    "marker", ["[1]", "[1][2]", "[2、1]", "[1, 2]", "[2，1]", "**[1]**"]
)
async def test_citation_rate_is_independent_of_hit_rate(plans, marker):
    model = conftest.FakeModel(
        [
            conftest.text_response(f"七天{marker}"),
            conftest.text_response("七天[2]"),
        ]
    )
    other = question()
    other.id = "other"
    report = await evaluation.run(plans, [question(), other], 2, "m", model)
    assert report["summary"]["hitRate"] == 1
    assert report["summary"]["citationRate"] == 0.5
    assert [r["passed"] for r in report["results"]] == [True, False]
    assert len(model.requests) == 2


async def test_keyword_must_come_from_cited_expected_evidence(plans):
    model = conftest.FakeModel([conftest.text_response("十天[1,2]")])
    result = await evaluation.check_question(
        plans, question("十天"), 2, "m", model
    )
    assert not result.passed and "十天" in result.reasons[0]


async def test_no_hits_cannot_support_a_citation():
    model = conftest.FakeModel([conftest.text_response("七天[1]")])
    q = evaluation.Question("q", "期限", keywords=["七天"])
    result = await evaluation.check_question([], q, 2, "m", model)
    assert (
        not result.hits and not result.passed and result.citation_valid is False
    )


@pytest.mark.parametrize("supported", [True, False, None, "true"])
async def test_judge_checks_claims_only_against_cited_text(plans, supported):
    verdict = {"pass": True, "reason": "測試"}
    if supported is not None:
        verdict["supported"] = supported
    model = conftest.FakeModel(
        [
            conftest.text_response("七天[1]"),
            conftest.text_response(json.dumps(verdict)),
        ]
    )
    result = await evaluation.check_question(
        plans, question(reference="七天"), 2, "m", model
    )
    assert result.passed is (supported is True)
    assert result.citation_valid
    request = json.loads(model.requests[1]["messages"][1]["content"])
    assert "甲方案申請期限：七天" in request["evidence"]["1"]
    assert "乙方案" not in str(request)
    assert len(model.requests) == 2


async def test_reference_alone_needs_answer_mode(plans):
    q = evaluation.Question("q", "申請期限", answer="七天")
    result = await evaluation.check_question(plans, q)
    assert not result.passed and "只有參考答案" in result.reasons[0]


async def test_source_location_and_numeric_keywords(tmp_path):
    write(
        tmp_path / "plans.md", "# 甲方案\n期限 1 天。\n\n# 乙方案\n期限 9 天。"
    )
    bases = [
        knowledge.KnowledgeBase("kb", "方案", knowledge.Knowledge(tmp_path))
    ]
    q = evaluation.Question("q", "乙方案期限", ["plans.md › 甲方案"], ["9"])
    result = await evaluation.check_question(bases, q)
    assert result.rank and not result.passed
    q.keywords = ["1"]
    q.question = "甲方案期限"
    model = conftest.FakeModel([conftest.text_response("七天[1]")])
    result = await evaluation.check_question(bases, q, 1, "m", model)
    assert result.rank == 1 and result.missing_keywords == ["1"]


async def test_any_matching_source_but_not_across_chunk_boundaries(plans):
    q = question("十天")
    q.sources = ["*.md"]
    assert (await evaluation.check_question(plans, q)).passed
    q.keywords = ["規定。乙方案"]
    assert not (await evaluation.check_question(plans, q)).passed
