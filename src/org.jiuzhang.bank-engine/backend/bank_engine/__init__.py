"""题库引擎 v2：42 表关系库、全量种子与无 JSON 的 DAO / 服务接口。"""

from .builder import build_engine
from .models import (
    Chapter,
    CreatedQuestion,
    Dictionaries,
    EngineStatus,
    KnowledgeNode,
    KnowledgePoint,
    QuestionPage,
    QuestionRecord,
    QuestionSummary,
    Textbook,
)
from .service import (
    chapters,
    create_question,
    dictionaries,
    ensure_ready,
    knowledge_point,
    knowledge_points,
    knowledge_tree,
    question,
    questions_of_point,
    status,
    textbooks,
)

__all__ = [
    "Chapter",
    "CreatedQuestion",
    "Dictionaries",
    "EngineStatus",
    "KnowledgeNode",
    "KnowledgePoint",
    "QuestionPage",
    "QuestionRecord",
    "QuestionSummary",
    "Textbook",
    "build_engine",
    "chapters",
    "create_question",
    "dictionaries",
    "ensure_ready",
    "knowledge_point",
    "knowledge_points",
    "knowledge_tree",
    "question",
    "questions_of_point",
    "status",
    "textbooks",
]
