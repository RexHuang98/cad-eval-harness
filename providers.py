"""统一不同厂商的多轮对话接口。

每个对话对象只有一个方法 send(prompt) -> Reply，运行器不需要知道背后是哪家的 API。
新增一家 OpenAI 兼容的服务，只需要在 PROVIDERS 里加一项。
"""
import os
import random
import time
from dataclasses import dataclass

import openai
from dotenv import load_dotenv
from google import genai
from google.genai import types

# 单次回复的输出上限（含思考），避免一次失控的思考产生高额费用。
# Kimi 的限流按这个上限预扣额度，而不是按实际用量，设得太大会更容易触发 429。
MAX_OUTPUT_TOKENS = 32768
MAX_ATTEMPTS = 8


@dataclass(frozen=True)
class Provider:
    key_env: str
    default_model: str
    thinking_levels: tuple[str, ...]
    default_thinking: str  # 不指定时厂商使用的级别，只用于记录
    temperature: float | None  # None 表示该模型不接受自定义温度，请求里不能带
    base_url: str | None = None  # None 表示使用 google-genai
    base_url_env: str = ""
    limit_param: str = ""


PROVIDERS = {
    "gemini": Provider(
        key_env="GEMINI_API_KEY",
        default_model="gemini-3.5-flash-lite",
        thinking_levels=("minimal", "low", "medium", "high"),
        default_thinking="minimal",
        temperature=0.0,
    ),
    "deepseek": Provider(
        key_env="DEEPSEEK_API_KEY",
        default_model="deepseek-flash",
        thinking_levels=("none", "low", "high", "max"),
        default_thinking="high",
        temperature=0.0,  # 只在 none 时有效，思考模式下会被服务端忽略
        base_url="https://api.deepseek.com",
        base_url_env="DEEPSEEK_BASE_URL",
        limit_param="max_tokens",
    ),
    "moonshot": Provider(
        key_env="MOONSHOT_API_KEY",
        default_model="kimi-k3.1-pro",
        thinking_levels=("low", "high", "max"),  # K3 系列不能关闭思考
        default_thinking="max",
        temperature=None,
        base_url="https://api.moonshot.ai/v1",
        base_url_env="MOONSHOT_BASE_URL",  # 国内平台的 key 要改成 https://api.moonshot.cn/v1
        limit_param="max_completion_tokens",
    ),
}


@dataclass(frozen=True)
class Reply:
    text: str
    finish_reason: str
    input_tokens: int = 0
    output_tokens: int = 0  # 含思考
    thinking_tokens: int = 0

    @property
    def truncated(self) -> bool:
        return self.finish_reason.lower() in ("length", "max_tokens")


class IncompleteReply(Exception):
    """服务端中途停止。这是服务问题，不是模型答错，必须重试而不能记成失败。"""


class GeminiChat:
    def __init__(self, client: genai.Client, model: str, system_prompt: str, thinking: str | None):
        config = types.GenerateContentConfig(system_instruction=system_prompt, temperature=0.0)
        if thinking:
            config.thinking_config = types.ThinkingConfig(thinking_level=thinking.upper())
        self._chat = client.chats.create(model=model, config=config)

    def send(self, prompt: str) -> Reply:
        r = self._chat.send_message(prompt)
        reason = r.candidates[0].finish_reason if r.candidates else None
        u = r.usage_metadata
        thinking = (u and u.thoughts_token_count) or 0
        return Reply(
            text=r.text or "",
            finish_reason=reason.name if reason else "NONE",
            input_tokens=(u and u.prompt_token_count) or 0,
            output_tokens=((u and u.candidates_token_count) or 0) + thinking,
            thinking_tokens=thinking,
        )


def is_retryable(e: Exception) -> bool:
    if isinstance(e, (IncompleteReply, openai.APIConnectionError)):
        return True
    if isinstance(e, openai.APIStatusError):
        # Kimi 余额不足也返回 429，重试没有意义
        return e.type != "exceeded_current_quota_error" and (
            e.status_code in (408, 409, 429) or e.status_code >= 500
        )
    return isinstance(e, openai.APIError)  # 流式输出中途收到的错误事件


class OpenAIChat:
    def __init__(self, client: openai.OpenAI, spec: Provider, model: str, system_prompt: str, thinking: str | None):
        self._client = client
        self._messages = [{"role": "system", "content": system_prompt}]
        self._params = {"model": model, spec.limit_param: MAX_OUTPUT_TOKENS}
        if spec.temperature is not None:
            self._params["temperature"] = spec.temperature
        if thinking:
            self._params["reasoning_effort"] = thinking

    def send(self, prompt: str) -> Reply:
        messages = self._messages + [{"role": "user", "content": prompt}]
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                reply, assistant = self._stream(messages)
                break
            except (openai.APIError, IncompleteReply) as e:
                if attempt == MAX_ATTEMPTS or not is_retryable(e):
                    raise
                time.sleep(min(2.0 * 2 ** (attempt - 1), 60.0) * random.uniform(0.75, 1.25))
        self._messages = messages + [assistant]
        return reply

    def _stream(self, messages: list[dict]) -> tuple[Reply, dict]:
        """思考可能持续几分钟，用流式输出避免连接因长时间没有数据而被中间网络断开。"""
        content, reasoning, finish, usage = [], [], None, None
        with self._client.chat.completions.create(
            messages=messages, stream=True, stream_options={"include_usage": True}, **self._params
        ) as stream:
            for chunk in stream:
                usage = chunk.usage or usage
                for choice in chunk.choices:
                    content.append(choice.delta.content or "")
                    reasoning.append(getattr(choice.delta, "reasoning_content", None) or "")
                    finish = choice.finish_reason or finish

        if finish not in ("stop", "length", "content_filter"):
            raise IncompleteReply(f"finish_reason={finish}")

        text, thoughts = "".join(content), "".join(reasoning)
        assistant = {"role": "assistant", "content": text}
        if thoughts:
            # Kimi 要求多轮对话原样带回思考内容；DeepSeek 会忽略它
            assistant["reasoning_content"] = thoughts
        details = usage and usage.completion_tokens_details
        return Reply(
            text=text,
            finish_reason=finish,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            thinking_tokens=(details and details.reasoning_tokens) or 0,
        ), assistant


def make_client(provider: str):
    spec = PROVIDERS[provider]
    load_dotenv()
    api_key = os.getenv(spec.key_env)
    if not api_key:
        raise ValueError(f"Missing {spec.key_env} in .env file!")
    if spec.base_url is None:
        # 并行运行时可能触发限流 (429)，由 SDK 做指数退避重试
        retry = types.HttpRetryOptions(attempts=MAX_ATTEMPTS, initial_delay=2.0, max_delay=60.0)
        return genai.Client(api_key=api_key, http_options=types.HttpOptions(retry_options=retry))
    # 重试由 OpenAIChat 负责：SDK 自带的重试不覆盖流式输出中途断开的情况
    return openai.OpenAI(
        api_key=api_key, base_url=os.getenv(spec.base_url_env) or spec.base_url, max_retries=0, timeout=600.0
    )


def start_chat(client, provider: str, model: str, system_prompt: str, thinking: str | None = None):
    spec = PROVIDERS[provider]
    if spec.base_url is None:
        return GeminiChat(client, model, system_prompt, thinking)
    return OpenAIChat(client, spec, model, system_prompt, thinking)
