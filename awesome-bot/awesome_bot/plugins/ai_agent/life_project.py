"""A small, runnable personal project based solely on public references."""

import re
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

_PROJECT_DATA = Path(__file__).resolve().parents[3] / "data" / "xiaoli-personal-project"
_CARDS = (
    (
        ("工具调用", "参数", "tool calling", "schema"),
        "工具调用先按参数约定构造调用。执行端仍需验证参数，并把结果交回给工作流。",
        "https://docs.langchain.com/oss/python/langchain/tools",
    ),
    (
        ("恢复", "checkpoint", "持久化", "中断"),
        "工作流可以按步骤保存检查点。恢复时沿用之前的状态，继续做未完成的步骤。",
        "https://docs.langchain.com/oss/python/langgraph/persistence",
    ),
    (
        ("评测", "回归", "evaluation", "数据集"),
        "先收集有预期结果的样例，再重复评测改动前后的版本，才能判断某个修改是否带来回归。",
        "https://www.langchain.com/langsmith/evaluation",
    ),
)
_FIXTURES = (
    ("工具调用的参数需要怎么处理？", 0),
    ("Agent 中断后怎么恢复？", 1),
    ("怎样做回归评测？", 2),
    ("这附近哪个菜市场便宜？", None),
)


def answer_public_question(question: str) -> tuple[str, str | None]:
    text = " ".join(re.findall(r"[\w\u3400-\u9fff]+", question.casefold()))
    scores = [sum(word in text for word in words) for words, _, _ in _CARDS]
    best = max(scores)
    if not best or scores.count(best) != 1:
        return "现有资料不足，可以补充一个更具体的问题。", None
    _, answer, url = _CARDS[scores.index(best)]
    return answer, url


def run_personal_project(persona_id: str, today: date) -> Path:
    """运行本地资料助手的演示用例，按角色和日期保存一次报告。"""
    directory = _PROJECT_DATA / persona_id
    result = directory / f"{today.isoformat()}.md"
    if result.is_file():
        return result
    lines = [
        "# 小黎的本地资料助手",
        "",
        f"运行日期 {today.isoformat()}",
        "",
        "## 问答演示",
        "",
    ]
    passed = 0
    for question, expected in _FIXTURES:
        answer, url = answer_public_question(question)
        expected_url = None if expected is None else _CARDS[expected][2]
        passed += url == expected_url
        source = f" [出处]({url})" if url else ""
        lines.extend((f"- **{question}** {answer}{source}", ""))
    lines.append(f"本次运行通过 {passed}/{len(_FIXTURES)} 项。")
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", suffix=".tmp", dir=directory, delete=False
    ) as temporary:
        temporary.write("\n".join(lines) + "\n")
    temporary_path = Path(temporary.name)
    try:
        # 报告完整写完才替换目标文件，读取端只会看到完整报告。
        temporary_path.replace(result)
    finally:
        temporary_path.unlink(missing_ok=True)
    return result


def latest_project_report(persona_id: str) -> Path | None:
    return max((_PROJECT_DATA / persona_id).glob("????-??-??.md"), default=None)
