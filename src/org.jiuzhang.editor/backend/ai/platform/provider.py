'AI Provider 抽象接口规范。'
from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Any
class AIProvider(ABC):
    'AI 模型提供者抽象基类。'
    @abstractmethod
    async def chat_completion(
        self,
        system_prompt: str,
        user_message: str,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        stream: bool = False,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        '执行对话补全。'
        ...
    @property
    @abstractmethod
    def provider_name(self) -> str:
        """返回提供者名称，用于日志与诊断。"""
        ...
    @property
    @abstractmethod
    def is_mock(self) -> bool:
        """返回是否处于 Mock 降级模式。"""
        ...
